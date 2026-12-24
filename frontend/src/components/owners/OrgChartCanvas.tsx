"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import { ChevronDown, ChevronsDownUp, ChevronsUpDown, LocateFixed, Maximize2, Plus, Search, X, ZoomIn, ZoomOut } from "lucide-react";
import type { OrgMember } from "@/stores/orgChartStore";

/**
 * The company chart: cards joined by thin lines, owners on the top row, everyone below their manager.
 * It only draws what it is given. Adding, removing and changing roles stay with the page that uses it.
 */

interface Props {
  tree: OrgMember[];
  /** the signed-in person's email, so their own card can say "You" */
  meEmail?: string | null;
  canEdit: boolean;
  isPrimaryViewer: boolean;
  statusMap?: Map<string, { integrated: boolean }>;
  filter?: "all" | "integrated" | "not";
  selectedId?: string | null;
  onSelect: (member: OrgMember) => void;
  onAdd: (parentEmail: string) => void;
  onDelete: (memberId: string) => void;
}

const MIN_ZOOM = 0.4;
const MAX_ZOOM = 1.5;
const BIG_COMPANY = 40; // above this many people the deeper levels start folded

const lower = (v?: string | null) => (v || "").trim().toLowerCase();

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  return ((parts[0][0] || "") + (parts.length > 1 ? parts[parts.length - 1][0] || "" : "")).toUpperCase();
}

/** "chief executive officer" -> "Chief Executive Officer", "ceo" -> "CEO" */
function prettyRole(role?: string): string {
  const r = (role || "").trim();
  if (!r) return "";
  if (r.length <= 4 && !r.includes(" ")) return r.toUpperCase() === "TEAM" ? "Team" : r.toUpperCase();
  return r.replace(/\b\w/g, (c) => c.toUpperCase());
}

function tint(seed: string): number {
  let h = 0;
  for (let i = 0; i < seed.length; i += 1) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  return h % 6;
}

interface Entry {
  node: OrgMember;
  parentId: string | null;
  depth: number;
}

function indexTree(nodes: OrgMember[]): Map<string, Entry> {
  const out = new Map<string, Entry>();
  const walk = (list: OrgMember[], parentId: string | null, depth: number) => {
    for (const node of list) {
      out.set(node.id, { node, parentId, depth });
      if (node.children?.length) walk(node.children, node.id, depth + 1);
    }
  };
  walk(nodes, null, 0);
  return out;
}

export default function OrgChartCanvas({ tree, meEmail, canEdit, isPrimaryViewer, statusMap, filter = "all", selectedId, onSelect, onAdd, onDelete }: Props) {
  const index = useMemo(() => indexTree(tree), [tree]);
  const people = useMemo(() => [...index.values()].map((e) => e.node), [index]);
  const me = useMemo(() => people.find((p) => lower(p.email) === lower(meEmail) && !!meEmail) ?? null, [people, meEmail]);

  const [folded, setFolded] = useState<Set<string>>(new Set());
  const [zoom, setZoom] = useState(1);
  const [natural, setNatural] = useState({ w: 0, h: 0 });
  const [flashId, setFlashId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [panning, setPanning] = useState(false);
  const [seeded, setSeeded] = useState(false);

  const viewportRef = useRef<HTMLDivElement>(null);
  const scaleRef = useRef<HTMLDivElement>(null);

  // A big company opens with the top levels only; a normal one opens fully, so everyone is visible straight away.
  // (Set while drawing, once, as soon as the chart has people: that is the pattern React advises for state that follows props.)
  if (!seeded && index.size > 0) {
    setSeeded(true);
    if (index.size > BIG_COMPANY) {
      setFolded(new Set([...index.entries()].filter(([, e]) => e.depth >= 2 && e.node.children?.length).map(([id]) => id)));
    }
  }

  // the real (unscaled) size of the chart, so the zoomed box can take exactly the room it needs
  useLayoutEffect(() => {
    const el = scaleRef.current;
    if (!el) return;
    const measure = () => setNatural({ w: el.offsetWidth, h: el.offsetHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [tree, folded]);

  const clamp = (z: number) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(z * 100) / 100));

  const fit = useCallback(() => {
    const box = viewportRef.current;
    if (!box || !natural.w) return;
    setZoom(clamp(Math.min(1, (box.clientWidth - 2) / natural.w)));
    box.scrollTo({ left: 0, top: 0 });
  }, [natural.w]);

  // a wide chart starts fitted to the width once, so it is not cut off at the right
  const fitted = useRef(false);
  useEffect(() => {
    if (fitted.current || !natural.w || !viewportRef.current) return;
    fitted.current = true;
    // never start smaller than 65%: a very wide chart is better scrolled (or fitted on purpose) than unreadable
    if (natural.w > viewportRef.current.clientWidth) setZoom(clamp(Math.max(0.65, (viewportRef.current.clientWidth - 2) / natural.w)));
  }, [natural.w]);

  // Ctrl / Cmd + wheel zooms the chart; a plain wheel scrolls the page as usual
  useEffect(() => {
    const box = viewportRef.current;
    if (!box) return;
    const onWheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      setZoom((z) => clamp(z + (e.deltaY < 0 ? 0.1 : -0.1)));
    };
    box.addEventListener("wheel", onWheel, { passive: false });
    return () => box.removeEventListener("wheel", onWheel);
  }, []);

  // drag the background to move around
  const pan = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || (e.target as HTMLElement).closest(".oc-card, button, input, a")) return;
    const box = viewportRef.current;
    if (!box) return;
    pan.current = { x: e.clientX, y: e.clientY, left: box.scrollLeft, top: box.scrollTop };
    box.setPointerCapture(e.pointerId);
    setPanning(true);
  };
  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const box = viewportRef.current;
    if (!pan.current || !box) return;
    box.scrollLeft = pan.current.left - (e.clientX - pan.current.x);
    box.scrollTop = pan.current.top - (e.clientY - pan.current.y);
  };
  const endPan = () => {
    pan.current = null;
    setPanning(false);
  };

  const focusOn = useCallback(
    (id: string) => {
      // open every manager above the person, then bring them to the middle and flash the card
      setFolded((prev) => {
        const next = new Set(prev);
        let cur = index.get(id)?.parentId ?? null;
        while (cur) {
          next.delete(cur);
          cur = index.get(cur)?.parentId ?? null;
        }
        return next;
      });
      setFlashId(id);
      window.setTimeout(() => {
        const card = viewportRef.current?.querySelector(`[data-oc-id="${CSS.escape(id)}"]`);
        card?.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
      }, 60);
      window.setTimeout(() => setFlashId((cur) => (cur === id ? null : cur)), 1800);
    },
    [index],
  );

  const toggle = (id: string) =>
    setFolded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const expandAll = () => setFolded(new Set());
  const collapseAll = () => setFolded(new Set([...index.entries()].filter(([, e]) => e.node.children?.length).map(([id]) => id)));

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return [];
    return people
      .filter((p) => [p.full_name, p.email, p.role, p.title, p.department].some((v) => (v || "").toLowerCase().includes(q)))
      .slice(0, 6);
  }, [people, query]);

  // People with no team of their own are stacked in one column under their manager, so a long row of them
  // does not make the whole chart as wide as the screen. Managers with a team sit beside that column.
  const renderKids = (kids: OrgMember[]): React.ReactNode => {
    const leaves = kids.filter((k) => !k.children?.length);
    if (leaves.length < 2) return kids.map(renderNode);
    const branches = kids.filter((k) => k.children?.length);
    return [
      <li key="stack" className="oc-stack-li">
        <ul className="oc-stack">{leaves.map(renderNode)}</ul>
      </li>,
      ...branches.map(renderNode),
    ];
  };

  const renderNode = (node: OrgMember): React.ReactNode => {
    const kids = node.children ?? [];
    const open = kids.length > 0 && !folded.has(node.id);
    const integrated = statusMap?.get(lower(node.email))?.integrated === true;
    const dim = filter === "integrated" ? !integrated : filter === "not" ? integrated : false;
    const isMe = !!me && me.id === node.id;
    const canRemove = canEdit && !node.virtual && node.owner !== "primary" && (node.owner !== "co" || isPrimaryViewer);
    const subtitle = prettyRole(node.title || node.role);
    const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        onSelect(node);
      }
    };
    return (
      <li key={node.id}>
        <div className="oc-wrap">
          <div
            className="oc-card"
            role="button"
            tabIndex={0}
            data-oc-id={node.id}
            data-owner={node.owner || undefined}
            data-me={isMe || undefined}
            data-dim={dim || undefined}
            data-selected={selectedId === node.id || undefined}
            data-flash={flashId === node.id || undefined}
            aria-label={`${node.full_name}, ${subtitle}${node.owner ? ", owner" : ""}${isMe ? ", you" : ""}`}
            onClick={() => onSelect(node)}
            onKeyDown={onKey}
          >
            {node.owner && <span className="oc-tag">{node.owner === "primary" ? "Primary owner" : "Owner"}</span>}
            {isMe && <span className="oc-tag oc-tag-you">You</span>}
            <span className={`oc-av oc-av-${tint(node.email || node.id)}`} aria-hidden="true">
              {initials(node.full_name || node.email)}
            </span>
            <span className="oc-body">
              <span className="oc-name">{node.full_name || node.email}</span>
              {subtitle && <span className="oc-role">{subtitle}</span>}
              {node.department && <span className="oc-dept">{node.department}</span>}
            </span>
            <span className="oc-dot" data-on={integrated} title={integrated ? "Connected to YesBoss" : "Not connected yet"} />
          </div>
          {canEdit && (
            <div className="oc-actions">
              <button type="button" className="oc-act" title="Add direct report" aria-label={`Add someone under ${node.full_name}`} onClick={() => onAdd(node.email)}>
                <Plus className="h-3 w-3" />
              </button>
              {canRemove && (
                <button type="button" className="oc-act oc-act-danger" title="Remove from the org chart" aria-label={`Remove ${node.full_name}`} onClick={() => onDelete(node.id)}>
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          )}
          {kids.length > 0 && (
            <button
              type="button"
              className="oc-count"
              aria-expanded={open}
              aria-label={`${kids.length} direct ${kids.length === 1 ? "report" : "reports"} of ${node.full_name}, ${open ? "fold" : "show"}`}
              title={`${kids.length} direct ${kids.length === 1 ? "report" : "reports"}`}
              onClick={() => toggle(node.id)}
            >
              {kids.length}
              <ChevronDown className="h-3 w-3" style={{ transform: open ? "rotate(180deg)" : undefined, transition: "transform .15s" }} />
            </button>
          )}
        </div>
        {open && <ul>{renderKids(kids)}</ul>}
      </li>
    );
  };

  if (tree.length === 0) return <div className="oc-empty">Nobody is on the org chart yet.</div>;

  return (
    <div className="oc">
      <div className="oc-toolbar">
        <div className="oc-search">
          <Search className="oc-search-icon h-4 w-4" aria-hidden="true" />
          <input
            type="search"
            value={query}
            placeholder="Find a person"
            aria-label="Find a person on the chart"
            onChange={(e) => {
              setQuery(e.target.value);
              setSearchOpen(true);
            }}
            onFocus={() => setSearchOpen(true)}
            onBlur={() => setSearchOpen(false)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setSearchOpen(false);
              if (e.key === "Enter" && matches[0]) {
                focusOn(matches[0].id);
                setSearchOpen(false);
              }
            }}
          />
          {searchOpen && matches.length > 0 && (
            <ul className="oc-results" role="listbox">
              {matches.map((m) => (
                <li key={m.id} role="option" aria-selected="false">
                  <button
                    type="button"
                    onMouseDown={(e) => {
                      e.preventDefault();
                      focusOn(m.id);
                      setSearchOpen(false);
                    }}
                  >
                    {m.full_name || m.email}
                    <small>{[prettyRole(m.title || m.role), m.department].filter(Boolean).join(" · ")}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <button type="button" className="oc-tool" onClick={() => me && focusOn(me.id)} disabled={!me} title={me ? "Scroll to your card" : "You are not on the chart"}>
          <LocateFixed className="h-4 w-4" /> Find me
        </button>
        <button type="button" className="oc-tool" onClick={expandAll} title="Show everyone">
          <ChevronsUpDown className="h-4 w-4" /> Expand all
        </button>
        <button type="button" className="oc-tool" onClick={collapseAll} title="Fold every team">
          <ChevronsDownUp className="h-4 w-4" /> Collapse all
        </button>
        <div className="oc-zoom" role="group" aria-label="Zoom">
          <button type="button" className="oc-tool" onClick={() => setZoom((z) => clamp(z - 0.1))} disabled={zoom <= MIN_ZOOM} aria-label="Zoom out">
            <ZoomOut className="h-4 w-4" />
          </button>
          <span aria-live="polite">{Math.round(zoom * 100)}%</span>
          <button type="button" className="oc-tool" onClick={() => setZoom((z) => clamp(z + 0.1))} disabled={zoom >= MAX_ZOOM} aria-label="Zoom in">
            <ZoomIn className="h-4 w-4" />
          </button>
          <button type="button" className="oc-tool" onClick={fit} aria-label="Fit the chart to the width" title="Fit to width">
            <Maximize2 className="h-4 w-4" />
          </button>
          <button type="button" className="oc-tool" onClick={() => { setZoom(1); viewportRef.current?.scrollTo({ left: 0, top: 0 }); }} aria-label="Reset zoom" title="Actual size">
            100%
          </button>
        </div>
      </div>

      <div
        ref={viewportRef}
        className="oc-viewport"
        data-panning={panning || undefined}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPan}
        onPointerCancel={endPan}
      >
        <div className="oc-sizer" style={natural.w ? { width: natural.w * zoom, height: natural.h * zoom } : undefined}>
          <div ref={scaleRef} className="oc-scale" style={{ transform: `scale(${zoom})` }}>
            <ul className="oc-roots">{tree.map(renderNode)}</ul>
          </div>
        </div>
      </div>
    </div>
  );
}
