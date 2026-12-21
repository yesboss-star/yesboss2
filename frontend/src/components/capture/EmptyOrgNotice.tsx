"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { CheckCircle, Loader2, Mail, Network, Send, X } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useOrgChartStore, type InviteResult } from "@/stores/orgChartStore";
import { displayNameOf, useSavedName } from "@/lib/displayName";

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const ORG_CHART_HREF = "/dashboard/settings?section=org-chart";

/** Pull the valid, distinct email addresses out of whatever the owner typed or pasted. */
function parseEmails(text: string): string[] {
  const out: string[] = [];
  for (const part of text.split(/[\s,;]+/)) {
    const e = part.trim().toLowerCase();
    if (e && EMAIL_RE.test(e) && !out.includes(e)) out.push(e);
  }
  return out;
}

function inviteMailto(emails: string[], orgName: string, ownerName: string): string {
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  const subject = `Join ${orgName} on YesBoss`;
  const body = [
    "Hi,",
    "",
    `${ownerName} added you to ${orgName} on YesBoss, the AI business OS where tasks, goals and meetings live in one place.`,
    "",
    `1. Sign up here: ${origin}/signup`,
    "2. Use this same email address, so we can match you to the team.",
    "3. Check your team details. The org chart (the team list) can also be uploaded in Settings.",
    "",
    "See you there!",
    ownerName,
  ].join("\n");
  return `mailto:${emails.join(",")}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
}

const STATUS_TEXT: Record<InviteResult["results"][number]["status"], string> = {
  sent: "invite sent",
  failed: "could not send the email",
  invalid: "not a valid email",
  is_you: "that is your own email",
  already_has_account: "already on YesBoss, added to your org chart",
  not_configured: "added to your org chart, but email sending is not set up on the server",
};

/**
 * Shown in Let's Talk, above the message bar, to an owner whose organization has nobody in it yet.
 * Tasks cannot be handed to people who are not on the org chart, so it says so and offers three ways forward:
 * open the org chart, email invites from YesBoss, or open the owner's own mail app with the invite already written.
 */
export default function EmptyOrgNotice() {
  const { user, role } = useAuth();
  const { organization } = useOrganizationStore();
  const members = useOrgChartStore((s) => s.members);
  const [checked, setChecked] = useState(false); // the org chart has been fetched at least once
  const [dismissed, setDismissed] = useState(false);
  const [typed, setTyped] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<InviteResult | null>(null);

  const orgId = organization?.id;
  const isOwner = role === "owner";
  const myEmail = (user?.email || "").toLowerCase();

  useEffect(() => {
    if (!isOwner || !orgId) return;
    let cancelled = false;
    useOrgChartStore
      .getState()
      .fetchOrgMembers(orgId)
      .finally(() => {
        // a failed fetch leaves the list empty, which is not the same as an empty organization
        if (!cancelled && !useOrgChartStore.getState().error) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, [isOwner, orgId]);

  const others = useMemo(() => members.filter((m) => (m.email || "").toLowerCase() !== myEmail), [members, myEmail]);
  const emails = useMemo(() => parseEmails(typed), [typed]);

  if (!isOwner || dismissed) return null;

  // after sending, keep showing what happened even though the organization is no longer empty
  if (result) {
    return (
      <div className="px-4 pb-2" role="status">
        <div className="flex items-start gap-3 rounded-2xl border-2 border-outline bg-background px-4 py-3 shadow-[3px_3px_0_var(--shadow-hard)]">
          <CheckCircle className="mt-0.5 h-5 w-5 flex-shrink-0" aria-hidden />
          <div className="min-w-0 flex-1 text-sm">
            <p className="font-bold">Invites done</p>
            <ul className="mt-1 space-y-0.5 text-text-muted">
              {result.results.map((r) => (
                <li key={r.email} className="break-all">
                  <span className="font-medium text-foreground">{r.email}</span>: {STATUS_TEXT[r.status]}
                </li>
              ))}
            </ul>
            <p className="mt-1.5 text-text-muted">They are on your org chart now, so you can assign them tasks. A task waits for them until they sign up.</p>
          </div>
          <button type="button" onClick={() => setDismissed(true)} className="cursor-pointer rounded-full p-1 hover:bg-surface" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
    );
  }

  if (!checked || others.length > 0) return null;

  const send = async () => {
    if (!emails.length || sending) return;
    setSending(true);
    setError("");
    try {
      setResult(await useOrgChartStore.getState().inviteByEmail(emails.map((email) => ({ email })), orgId));
      setTyped("");
    } catch (e: any) {
      setError(e?.message || "Could not send the invites. Please try again.");
    } finally {
      setSending(false);
    }
  };

  const storedName = useSavedName();
  const ownerName = displayNameOf(user, storedName) || "Your colleague";

  return (
    <div className="px-4 pb-2">
      <div className="rounded-2xl border-2 border-outline bg-highlight px-4 py-3 text-on-highlight shadow-[3px_3px_0_var(--shadow-hard)]" role="region" aria-label="Your organization is empty">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-sm font-bold">Your organization is still empty</p>
            <p className="mt-0.5 text-sm">
              Nobody can be assigned a task yet. Add your team to the org chart, or invite them by email.
            </p>
          </div>
          <button type="button" onClick={() => setDismissed(true)} className="cursor-pointer rounded-full p-1 hover:bg-black/10" aria-label="Hide this message">
            <X className="h-4 w-4" />
          </button>
        </div>

        <form
          className="mt-3 flex flex-col gap-2 sm:flex-row"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <label className="sr-only" htmlFor="invite-emails">Email addresses to invite</label>
          <input
            id="invite-emails"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            placeholder="prince@company.com, trisha@company.com"
            inputMode="email"
            autoComplete="off"
            className="min-w-0 flex-1 rounded-xl border-2 border-outline bg-background px-3 py-2 text-sm text-foreground placeholder:text-text-muted focus:outline-none"
          />
          <button
            type="submit"
            disabled={!emails.length || sending}
            className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-full border-2 border-outline bg-background px-4 py-2 text-sm font-bold text-foreground shadow-[3px_3px_0_var(--shadow-hard)] transition-all hover:-translate-x-px hover:-translate-y-px disabled:cursor-not-allowed disabled:opacity-60"
          >
            {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
            {sending ? "Sending…" : emails.length > 1 ? `Send ${emails.length} invites` : "Send invite"}
          </button>
        </form>
        {error && (
          <p className="mt-2 text-sm font-semibold" role="alert">
            {error}
          </p>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm font-semibold">
          <Link
            href={ORG_CHART_HREF}
            className="inline-flex items-center gap-1.5 rounded-full border-2 border-outline bg-background px-3.5 py-1.5 text-foreground hover:bg-surface"
          >
            <Network className="h-4 w-4" aria-hidden /> Open org chart
          </Link>
          <a
            href={inviteMailto(emails, organization?.name || "my company", ownerName)}
            className="inline-flex items-center gap-1.5 rounded-full border-2 border-outline bg-background px-3.5 py-1.5 text-foreground hover:bg-surface"
          >
            <Mail className="h-4 w-4" aria-hidden /> Write it in my mail app
          </a>
        </div>
      </div>
    </div>
  );
}
