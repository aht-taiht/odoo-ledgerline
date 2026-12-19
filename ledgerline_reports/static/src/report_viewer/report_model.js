/**
 * Plain (non reactive) data model of the report viewer (`05` §5.5.1).
 *
 * - nodes: Map<lineId, line> + children: Map<parentId|null, lineId[]> (no
 *   parent/child inference from id prefixes, C4)
 * - pages per group line, at most MAX_PAGES pages kept (BR-PG-05)
 * - flatten(): linear list of visible rows built with an explicit stack (S6)
 *
 * The component bumps a version counter after each mutation to re-render.
 */

export const MAX_PAGES = 20;
export const MAX_GAP_ROWS = 4000;

export class ReportTree {
    constructor() {
        this.reset();
    }

    reset() {
        this.payload = null;
        this.columns = [];
        this.nodes = new Map();
        this.children = new Map();
        /** @type {Map<string, {pages: Object[], loading: string|false, error: boolean}>} */
        this.groups = new Map();
        this.unfolded = new Set();
    }

    /**
     * @param {Object} payload server payload
     * @param {Set<string>} [keepUnfolded] lines to keep unfolded (ids)
     */
    setPayload(payload, keepUnfolded) {
        const previouslyUnfolded = keepUnfolded || this.unfolded;
        this.payload = payload;
        this.columns = payload.columns || [];
        this.nodes = new Map();
        this.children = new Map();
        this.groups = new Map();
        this.unfolded = new Set();
        for (const line of payload.lines || []) {
            this.nodes.set(line.id, line);
            const parent = line.parent || null;
            if (!this.children.has(parent)) {
                this.children.set(parent, []);
            }
            this.children.get(parent).push(line.id);
        }
        for (const id of previouslyUnfolded) {
            if (this.isFoldable(id)) {
                this.unfolded.add(id);
            }
        }
    }

    isFoldable(id) {
        const node = this.nodes.get(id);
        return Boolean(node && node.foldable);
    }

    hasDetails(id) {
        const node = this.nodes.get(id);
        return Boolean(node && node.group && node.group.count > 0);
    }

    isUnfolded(id) {
        const node = this.nodes.get(id);
        if (!node) {
            return false;
        }
        return node.foldable ? this.unfolded.has(id) : true;
    }

    // ------------------------------------------------------------------
    // Pages
    // ------------------------------------------------------------------
    group(id) {
        if (!this.groups.has(id)) {
            this.groups.set(id, { pages: [], loading: false, error: false });
        }
        return this.groups.get(id);
    }

    loadedCount(id) {
        return this.group(id).pages.reduce((total, page) => total + page.rows.length, 0);
    }

    /**
     * Insert a page returned by the server.
     * @param {string} id group line id
     * @param {Object} page server page
     * @param {"first"|"next"|"prev"|"last"} direction
     * @param {number} [anchorIndex] index of the page it continues (next/prev)
     * @returns {number} index of the inserted page
     */
    addPage(id, page, direction, anchorIndex) {
        const group = this.group(id);
        const entry = {
            rows: page.rows || [],
            cursorPrev: page.cursor_prev,
            cursorNext: page.cursor_next,
            hasPrev: page.has_prev,
            hasNext: page.has_next,
            linkedPrev: false, // contiguous with the page before it in `pages`
        };
        let index;
        if (direction === "first") {
            group.pages = [entry];
            index = 0;
        } else if (direction === "last") {
            const last = group.pages.at(-1);
            if (last && !last.hasNext) {
                return group.pages.length - 1; // already at the end
            }
            // drop overlap with already loaded rows (small ledgers)
            const known = new Set(group.pages.flatMap((p) => p.rows.map((r) => r.id)));
            entry.rows = entry.rows.filter((row) => !known.has(row.id));
            group.pages.push(entry);
            index = group.pages.length - 1;
            if (entry.rows.length && last && entry.rows.length < (page.rows || []).length) {
                entry.linkedPrev = true;
                last.hasNext = false;
            }
        } else if (direction === "next") {
            index = anchorIndex + 1;
            entry.linkedPrev = true;
            group.pages.splice(index, 0, entry);
            this._mergeWithFollowing(group, index);
        } else {
            index = anchorIndex;
            const following = group.pages[index];
            group.pages.splice(index, 0, entry);
            if (following) {
                following.linkedPrev = true;
                // rows reloaded above a dropped area: the remaining gap shrinks
                if (following.droppedRows) {
                    entry.droppedRows = Math.max(following.droppedRows - entry.rows.length, 0);
                    following.droppedRows = 0;
                }
            }
        }
        this._capPages(group, index);
        return group.pages.indexOf(entry);
    }

    _mergeWithFollowing(group, index) {
        const page = group.pages[index];
        const following = group.pages[index + 1];
        if (!following) {
            return;
        }
        const followingIds = new Set(following.rows.map((r) => r.id));
        const overlap = page.rows.findIndex((row) => followingIds.has(row.id));
        if (overlap >= 0) {
            page.rows = page.rows.slice(0, overlap);
            page.hasNext = true;
            following.linkedPrev = true;
        } else if (!page.hasNext) {
            following.linkedPrev = true;
        }
    }

    /** Keep at most MAX_PAGES pages: drop the page farthest from `keepIndex`. */
    _capPages(group, keepIndex) {
        while (group.pages.length > MAX_PAGES) {
            const dropFirst = keepIndex > group.pages.length / 2;
            if (dropFirst) {
                const dropped = group.pages.shift();
                group.pages[0].linkedPrev = false;
                // keep the height of the dropped rows (BR-PG-05): the gap becomes N rows high
                group.pages[0].droppedRows = (dropped.droppedRows || 0) + dropped.rows.length;
                keepIndex -= 1;
            } else {
                const dropped = group.pages.pop();
                group.pages.at(-1).hasNext = true;
                group.pages.at(-1).cursorNext = group.pages.at(-1).cursorNext || dropped.cursorPrev;
            }
        }
    }

    clearPages(id) {
        this.groups.delete(id);
    }

    // ------------------------------------------------------------------
    // Flatten (visible rows)
    // ------------------------------------------------------------------
    /**
     * @param {Object} opts
     * @param {(line: Object) => boolean} [opts.lineFilter] keep a line (and its ancestors)
     * @param {(line: Object) => boolean} [opts.hideLine] hide a line and its descendants
     * @returns {Object[]} rows: {type, id, node|row, depth, groupId}
     */
    flatten({ lineFilter, hideLine } = {}) {
        const out = [];
        let keep = null;
        if (lineFilter) {
            keep = new Set();
            for (const [id, node] of this.nodes) {
                if (lineFilter(node)) {
                    let current = id;
                    while (current && !keep.has(current)) {
                        keep.add(current);
                        current = this.nodes.get(current)?.parent || null;
                    }
                }
            }
        }
        const stack = [...(this.children.get(null) || [])].reverse();
        while (stack.length) {
            const id = stack.pop();
            const node = this.nodes.get(id);
            if (!node || (keep && !keep.has(id)) || (hideLine && hideLine(node))) {
                continue;
            }
            out.push({ type: "line", id, node, depth: node.depth || 1 });
            if (!this.isUnfolded(id)) {
                continue;
            }
            if (this.hasDetails(id)) {
                this._pushDetails(out, node);
            }
            const kids = this.children.get(id) || [];
            for (let i = kids.length - 1; i >= 0; i--) {
                stack.push(kids[i]);
            }
        }
        return out;
    }

    _pushDetails(out, node) {
        const id = node.id;
        const depth = (node.depth || 1) + 1;
        const group = this.group(id);
        if (!group.pages.length) {
            out.push({ type: "loader", id: `${id}#loader`, groupId: id, depth, direction: "first" });
            return;
        }
        const first = group.pages[0];
        if (node.group.initial !== null && node.group.initial !== undefined && !first.hasPrev) {
            out.push({ type: "initial", id: `${id}#initial`, groupId: id, depth, node });
        }
        group.pages.forEach((page, index) => {
            if (page.hasPrev && !page.linkedPrev) {
                const dropped = page.droppedRows || 0;
                out.push({
                    type: "gap",
                    id: `${id}#gap${index}`,
                    groupId: id,
                    depth,
                    pageIndex: index,
                    auto: dropped > 0,
                    missing: dropped || Math.max(node.group.count - this.loadedCount(id), 0),
                });
                for (let k = 1; k < Math.min(dropped, MAX_GAP_ROWS); k++) {
                    out.push({ type: "gapfill", id: `${id}#gap${index}_${k}`, groupId: id, depth, pageIndex: index });
                }
            }
            for (const row of page.rows) {
                out.push({ type: "detail", id: row.id, row, groupId: id, depth });
            }
        });
        const last = group.pages.at(-1);
        if (last.hasNext) {
            out.push({
                type: "loader",
                id: `${id}#more`,
                groupId: id,
                depth,
                direction: "next",
                pageIndex: group.pages.length - 1,
            });
        }
    }
}

/**
 * Growth (%) between two values (BR-CP-02): one decimal, "n/a" when the
 * comparison value is 0.
 */
export function growth(current, previous) {
    if (typeof current !== "number" || typeof previous !== "number") {
        return null;
    }
    if (!previous) {
        return { text: "n/a", direction: 0 };
    }
    const value = ((current - previous) / Math.abs(previous)) * 100;
    return { text: `${Math.abs(value).toFixed(1)}%`, direction: Math.sign(Math.round(value * 10)) };
}

/**
 * Request sequencing: results of an older request are ignored (BR-OP-05).
 */
export class RequestSequencer {
    constructor() {
        this.current = 0;
    }
    next() {
        this.current += 1;
        return this.current;
    }
    isLatest(seq) {
        return seq === this.current;
    }
}
