"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Check, Loader2, Sparkles, X } from "lucide-react";
import { Badge, Button, Card, Select } from "@/components/ui";
import { useAuth } from "@/contexts/AuthContext";
import { useOrganizationStore } from "@/stores/organizationStore";
import {
  ApiProblem,
  choosePack,
  decideSuggestion,
  loadSettings,
  loadTargets,
  loadTeamProfiles,
  loadTeamSummary,
  saveSettings,
  saveTarget,
  suggestFor,
  type TargetPack,
  type TeamMember,
  type TeamRow,
} from "@/lib/employeeDashboard";

const PACK_OPTIONS = [
  { value: "auto", label: "Automatic (from department)" },
  { value: "generic", label: "General" },
  { value: "sales", label: "Sales" },
  { value: "finance", label: "Finance" },
  { value: "hr", label: "HR" },
];

const SUGGEST_RESULT: Record<string, string> = {
  suggested: "A suggestion is waiting below.",
  too_soon: "A suggestion was made a moment ago.",
  no_documents: "This person has not uploaded any documents yet.",
  nothing_to_suggest: "Their documents do not point to a specific dashboard.",
  already_that: "Their dashboard already fits their documents.",
  manual: "You chose this one by hand, so it was left alone.",
  rejected_before: "You already said no to that dashboard.",
};

const SOURCE_LABEL: Record<string, string> = { default: "from department", manual: "set by you", "ai-approved": "AI suggestion, approved by you" };

function messageOf(e: unknown): string {
  return e instanceof ApiProblem ? e.message : "Something went wrong. Please try again.";
}

function Switch({ label, hint, on, busy, onChange }: { label: string; hint: string; on: boolean; busy: boolean; onChange: (next: boolean) => void }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <div>
        <div className="font-bold text-foreground">{label}</div>
        <div className="text-xs font-medium text-text-muted">{hint}</div>
      </div>
      <Button variant={on ? "primary" : "secondary"} size="sm" disabled={busy} onClick={() => onChange(!on)} aria-pressed={on}>
        {busy && <Loader2 className="h-4 w-4 animate-spin" />} {on ? "On" : "Off"}
      </Button>
    </div>
  );
}

function SuggestionBox({ member, onDone }: { member: TeamMember; onDone: (note: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const s = member.profile.suggestion;
  if (!s) return null;

  const decide = async (action: "approve" | "reject") => {
    setBusy(true);
    setProblem("");
    try {
      await decideSuggestion(member.member_id, action);
      onDone(action === "approve" ? `${member.full_name || member.email} now has the ${s.pack_label} dashboard.` : `Kept as it was. ${s.pack_label} will not be suggested again for ${member.full_name || member.email}.`);
    } catch (e) {
      setProblem(messageOf(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 rounded-2xl border-2 border-dashed border-outline p-3" style={{ background: "color-mix(in srgb, var(--c-purple) 12%, transparent)" }}>
      <div className="flex items-center gap-2 text-sm font-extrabold text-foreground">
        <Sparkles className="h-4 w-4" /> AI suggests the {s.pack_label} dashboard
        {s.confidence !== null && <Badge variant="secondary">{Math.round(s.confidence * 100)}% sure</Badge>}
        {s.source === "keywords" && <Badge variant="outline">word count</Badge>}
      </div>
      {s.reason && <p className="mt-1 text-sm font-medium text-foreground">{s.reason}</p>}
      {s.evidence ? (
        <blockquote className="mt-2 border-l-4 border-outline pl-3 text-sm italic text-text-muted">&ldquo;{s.evidence}&rdquo;{s.file ? ` (${s.file})` : ""}</blockquote>
      ) : (
        <p className="mt-2 text-xs font-bold text-text-muted">No exact quote could be checked in the document, so treat this with care.</p>
      )}
      <p className="mt-2 text-xs font-medium text-text-muted">Nothing changes until you approve.</p>
      <div className="mt-2 flex gap-2">
        <Button size="sm" disabled={busy} onClick={() => decide("approve")}><Check className="h-4 w-4" /> Approve</Button>
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => decide("reject")}><X className="h-4 w-4" /> Reject</Button>
      </div>
      {problem && <p role="alert" className="mt-2 text-xs font-bold text-rose-500">{problem}</p>}
    </div>
  );
}

function MemberCard({ member, onChanged, onNote }: { member: TeamMember; onChanged: () => void; onNote: (note: string) => void }) {
  const [busy, setBusy] = useState(false);
  const p = member.profile;

  const pick = async (pack: string) => {
    setBusy(true);
    try {
      await choosePack(member.member_id, pack);
      onChanged();
    } catch (e) {
      onNote(messageOf(e));
    } finally {
      setBusy(false);
    }
  };

  const suggest = async () => {
    setBusy(true);
    try {
      const out = await suggestFor(member.member_id);
      onNote(SUGGEST_RESULT[out.status] ?? "Done.");
      onChanged();
    } catch (e) {
      onNote(messageOf(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="!rounded-2xl !p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate font-bold text-foreground">{member.full_name || member.email}</div>
          <div className="truncate text-xs font-medium text-text-muted">{member.email}{p.primary_department ? ` · ${p.primary_department}` : " · no department set"}</div>
          <div className="mt-1 text-sm font-medium text-foreground">
            <span className="font-extrabold">{p.pack_label}</span> dashboard <span className="text-xs text-text-muted">({SOURCE_LABEL[p.source] ?? p.source})</span>
          </div>
        </div>
        <div className="flex w-full flex-col gap-2 sm:w-64">
          <Select value={p.source === "default" ? "auto" : p.pack} onValueChange={pick} options={PACK_OPTIONS} disabled={busy} />
          <Button variant="secondary" size="sm" onClick={suggest} disabled={busy}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />} Suggest from their documents
          </Button>
        </div>
      </div>
      <SuggestionBox member={member} onDone={(note) => { onNote(note); onChanged(); }} />
    </Card>
  );
}

function TargetsEditor({ orgId }: { orgId: string }) {
  const [packs, setPacks] = useState<TargetPack[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");

  const refresh = useCallback(() => loadTargets(orgId).then((out) => setPacks(out.packs)).catch((e) => setNote(messageOf(e))), [orgId]);
  useEffect(() => {
    let live = true;
    loadTargets(orgId).then((out) => live && setPacks(out.packs)).catch((e) => live && setNote(messageOf(e)));
    return () => {
      live = false;
    };
  }, [orgId]);

  const save = async (pack: string, kpi: string, clear: boolean) => {
    const id = `${pack}:${kpi}`;
    const value = clear ? null : Number(drafts[id]);
    if (!clear && (!Number.isFinite(value) || (value as number) <= 0)) {
      setNote("A target must be a number above zero.");
      return;
    }
    try {
      await saveTarget(orgId, pack, kpi, value);
      setDrafts((d) => ({ ...d, [id]: "" }));
      setNote(clear ? "Target cleared." : "Target saved.");
      await refresh();
    } catch (e) {
      setNote(messageOf(e));
    }
  };

  if (!packs) return <Loader2 className="mx-auto my-6 h-6 w-6 animate-spin text-text-muted" aria-label="Loading targets" />;
  return (
    <div className="space-y-4">
      {packs.map((pack) => (
        <Card key={pack.pack} className="!rounded-2xl !p-4">
          <h3 className="mb-2 font-extrabold text-foreground">{pack.label}</h3>
          <div className="space-y-2">
            {pack.kpis.map((k) => {
              const id = `${pack.pack}:${k.key}`;
              return (
                <div key={k.key} className="flex flex-wrap items-center gap-2">
                  <div className="min-w-40 flex-1 text-sm font-bold text-foreground">
                    {k.label} <span className="text-xs font-medium text-text-muted">per {k.target_period ?? k.period}</span>
                  </div>
                  <div className="w-24 text-right text-sm font-bold text-foreground">{k.target ?? "no target"}</div>
                  <input
                    type="number" min={0} inputMode="decimal" value={drafts[id] ?? ""} onChange={(e) => setDrafts((d) => ({ ...d, [id]: e.target.value }))}
                    placeholder="New target" aria-label={`New target for ${k.label}`}
                    className="h-9 w-28 rounded-full border-2 border-outline bg-surface px-3 text-sm font-bold text-foreground outline-none focus-visible:ring-2 focus-visible:ring-primary"
                  />
                  <Button size="sm" onClick={() => save(pack.pack, k.key, false)}>Save</Button>
                  {k.target !== null && <Button size="sm" variant="ghost" onClick={() => save(pack.pack, k.key, true)}>Clear</Button>}
                </div>
              );
            })}
          </div>
        </Card>
      ))}
      {note && <p role="status" className="text-sm font-bold text-text-muted">{note}</p>}
    </div>
  );
}

function TeamWeek({ rows }: { rows: TeamRow[] }) {
  if (rows.length === 0) return <p className="text-sm font-medium text-text-muted">No team members yet.</p>;
  return (
    <div className="overflow-x-auto rounded-2xl border-2 border-outline bg-surface">
      <table className="w-full min-w-[520px] text-left text-sm">
        <thead className="text-xs uppercase text-text-muted">
          <tr><th className="p-3">Person</th><th className="p-3">Dashboard</th><th className="p-3">Open</th><th className="p-3">Late</th><th className="p-3">Done this week</th><th className="p-3">Numbers vs target</th></tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.email} className="border-t border-border">
              <td className="p-3 font-bold text-foreground">{r.name}</td>
              <td className="p-3 text-text-muted">{r.pack}</td>
              <td className="p-3">{r.open}</td>
              <td className={r.late ? "p-3 font-extrabold text-rose-500" : "p-3"}>{r.late}</td>
              <td className="p-3">{r.done_this_week}</td>
              <td className="p-3">{r.kpi_percent === null ? "-" : `${r.kpi_percent}%`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The owner's page for employee dashboards: switch on, who gets which one, approve AI suggestions, targets, the week. */
export default function TeamDashboards() {
  const { role } = useAuth();
  const orgId = useOrganizationStore((s) => s.organization?.id) ?? "";
  const [settings, setSettings] = useState<{ enabled: boolean; landing: boolean } | null>(null);
  const [members, setMembers] = useState<TeamMember[] | null>(null);
  const [rows, setRows] = useState<TeamRow[] | null>(null);
  const [problem, setProblem] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState("");

  const refreshMembers = useCallback(() => {
    if (!orgId) return;
    loadTeamProfiles(orgId).then((out) => setMembers(out.members)).catch((e) => setProblem(messageOf(e)));
  }, [orgId]);

  useEffect(() => {
    if (!orgId) return;
    let live = true;
    loadSettings(orgId).then((s) => live && setSettings(s)).catch((e) => live && setProblem(messageOf(e)));
    loadTeamProfiles(orgId).then((out) => live && setMembers(out.members)).catch((e) => live && setProblem(messageOf(e)));
    loadTeamSummary(orgId).then((out) => live && setRows(out.members)).catch(() => {});
    return () => {
      live = false;
    };
  }, [orgId]);

  const change = async (name: string, next: { enabled?: boolean; landing?: boolean }) => {
    setBusy(name);
    setNote("");
    try {
      setSettings(await saveSettings(orgId, next));
    } catch (e) {
      setNote(messageOf(e));
    } finally {
      setBusy("");
    }
  };

  if (role === "employee") {
    return <p className="py-16 text-center font-bold text-foreground">This page is for company owners.</p>;
  }
  if (problem && !settings) {
    return (
      <div className="mx-auto max-w-xl py-16 text-center">
        <p className="text-lg font-extrabold text-foreground">Could not open this page</p>
        <p className="mt-2 text-sm font-medium text-text-muted">{problem}</p>
      </div>
    );
  }
  if (!settings || !members) {
    return <div className="grid place-items-center py-24" role="status" aria-label="Loading"><Loader2 className="h-8 w-8 animate-spin text-text-muted" /></div>;
  }

  const waiting = members.filter((m) => m.profile.suggestion).length;
  return (
    <div className="mx-auto max-w-4xl space-y-8 pb-24">
      {note && (
        <button
          type="button" role="status" onClick={() => setNote("")}
          className="fixed bottom-24 left-1/2 z-40 max-w-[92vw] -translate-x-1/2 cursor-pointer rounded-full border-2 border-outline bg-surface px-4 py-2 text-sm font-bold text-foreground shadow-[3px_3px_0_var(--shadow-hard)]"
        >
          {note} <span className="ml-2 text-text-muted">Dismiss</span>
        </button>
      )}
      <header>
        <h1 className="text-2xl font-extrabold text-foreground">Team dashboards</h1>
        <p className="mt-1 text-sm font-medium text-text-muted">
          Choose what each person&apos;s own dashboard (&ldquo;My Day&rdquo;) shows. Your own dashboard is not affected.{" "}
          <Link href="/dashboard/me" className="underline underline-offset-4">Preview My Day</Link>
        </p>
      </header>

      <Card className="space-y-4 !rounded-2xl !p-4">
        <Switch label="Employee dashboard" hint="Employees get a My Day page in their menu." on={settings.enabled} busy={busy === "enabled"} onChange={(v) => change("enabled", { enabled: v })} />
        <Switch label="Open on My Day" hint="Employees land on My Day when they sign in, instead of Let's Talk. Let's Talk stays in their menu." on={settings.landing} busy={busy === "landing"} onChange={(v) => change("landing", { landing: v })} />
      </Card>

      <section aria-label="Team">
        <h2 className="mb-1 text-lg font-extrabold text-foreground">Who gets which dashboard</h2>
        <p className="mb-3 text-sm font-medium text-text-muted">
          {waiting ? `${waiting} AI suggestion${waiting === 1 ? " is" : "s are"} waiting for you.` : "AI can suggest a dashboard from the documents a person uploaded. It only suggests; you approve."}
        </p>
        <div className="space-y-3">
          {members.length === 0 && <p className="text-sm font-medium text-text-muted">No team members yet.</p>}
          {members.map((m) => (
            <MemberCard key={m.member_id} member={m} onChanged={refreshMembers} onNote={setNote} />
          ))}
        </div>
      </section>

      <section aria-label="Targets">
        <h2 className="mb-1 text-lg font-extrabold text-foreground">Targets</h2>
        <p className="mb-3 text-sm font-medium text-text-muted">Employees log these numbers on their own dashboard. A target turns them into progress.</p>
        <TargetsEditor orgId={orgId} />
      </section>

      <section aria-label="Team this week">
        <h2 className="mb-3 text-lg font-extrabold text-foreground">This week</h2>
        <TeamWeek rows={rows ?? []} />
      </section>
    </div>
  );
}
