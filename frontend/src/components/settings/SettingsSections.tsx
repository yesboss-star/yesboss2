"use client";

import { useState, useEffect } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Card, CardContent, CardHeader, CardTitle, Tabs, TabsContent, Button } from "@/components/ui";
import { Bell, Volume2, Mail, Smartphone, Plug, MessageSquare, User, Sparkles, Lightbulb, Activity } from "lucide-react";
import OrchestrationView from "@/components/owners/OrchestrationView";
import { SuggestedDocumentsCard } from "@/components/owners/SuggestedDocumentsCard";
import { YourFilesCard } from "@/components/owners/YourFilesCard";
import ZohoConnectButton from "@/components/owners/ZohoConnectButton";
import GoogleConnectButton from "@/components/owners/GoogleConnectButton";
import { useZohoStore } from "@/stores/zohoStore";
import { useGoogleStore } from "@/stores/googleStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useUIStore } from "@/stores/uiStore";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

function getAuthHeaders(): Record<string, string> {
  const token = localStorage.getItem("yesboss_id_token");
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return headers;
}

const NOTIF_TYPES = [
  { key: "task_assigned", label: "Task Assigned" },
  { key: "task_status", label: "Task Status Changed" },
  { key: "task_completed", label: "Task Completed" },
  { key: "task_comment", label: "Comments on My Tasks" },
  { key: "task_due_changed", label: "Due Date Changed" },
  { key: "goal_created", label: "Goal Created" },
  { key: "goal_assigned", label: "Goal Assigned" },
  { key: "goal_status", label: "Goal Status Changed" },
  { key: "alert", label: "Alerts" },
];

const CLIQ_TYPES = [
  { key: "task_assigned", label: "Task Assigned" },
  { key: "task_status", label: "Task Status Changed" },
  { key: "task_completed", label: "Task Completed" },
  { key: "task_comment", label: "Comments on My Tasks" },
  { key: "task_due_changed", label: "Due Date Changed" },
  { key: "task_escalation", label: "Escalations" },
  { key: "reminders_as_me", label: "Deadline reminders to my assignees, sent from my own Cliq account" },
  { key: "weekly_digest", label: "Weekly Summary" },
  { key: "alert", label: "Alerts" },
];

const DEFAULT_CLIQ_PREFS: Record<string, boolean> = Object.fromEntries(
  CLIQ_TYPES.map((t) => [t.key, t.key !== "weekly_digest"])
);

const DEFAULT_PREFS = {
  email: Object.fromEntries(NOTIF_TYPES.map((t) => [t.key, true])),
  push: Object.fromEntries(NOTIF_TYPES.map((t) => [t.key, true])),
  in_app: Object.fromEntries(NOTIF_TYPES.map((t) => [t.key, true])),
  cliq: DEFAULT_CLIQ_PREFS,
  sound: true,
  digest: { enabled: false, frequency: "never" },
};

export type SettingsTab = "org-chart" | "data" | "notifications" | "integrations" | "feedback" | "about-you";

export default function SettingsSections({ tab }: { tab: SettingsTab }) {
  const [prefs, setPrefs] = useState<any>(DEFAULT_PREFS);
  const [loading, setLoading] = useState(true);
  const [understanding, setUnderstanding] = useState<any>(null);
  const [understandingLoading, setUnderstandingLoading] = useState(true);
  const { cliqStatus, connected: zohoConnected, crmEnabled, connecting: zohoConnecting, connect: connectZoho } = useZohoStore();
  const { organization } = useOrganizationStore();

  useEffect(() => {
    const headers = getAuthHeaders();
    useZohoStore.getState().checkCliqStatus();
    fetch(`${API_URL}/notification-preferences`, { headers })
      .then((r) => r.json())
      .then((data) => {
        if (data.preferences) setPrefs(data.preferences);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  // "About you" is written by the AI each time it is asked for (several seconds), so ask only when that part is open
  useEffect(() => {
    if (tab !== "about-you") return;
    fetch(`${API_URL}/me/understanding`, { headers: getAuthHeaders() })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (data) setUnderstanding(data);
      })
      .catch(() => {})
      .finally(() => setUnderstandingLoading(false));
  }, [tab]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("zoho") === "connected") {
      const url = new URL(window.location.href);
      url.searchParams.delete("zoho");
      window.history.replaceState({}, "", url.toString());
      useZohoStore.getState().checkStatus();
      if (window.opener && window.opener !== window) {
        window.close();
      } else {
        useUIStore.getState().addNotification({
          type: "success",
          title: "Zoho Connected",
          message: "Your Zoho account has been connected successfully.",
        });
      }
    }
    if (params.get("google") === "connected") {
      const url = new URL(window.location.href);
      url.searchParams.delete("google");
      window.history.replaceState({}, "", url.toString());
      useGoogleStore.getState().checkStatus();
      if (window.opener && window.opener !== window) {
        window.close();
      } else {
        useUIStore.getState().addNotification({
          type: "success",
          title: "Google Connected",
          message: "Your Google account has been connected successfully.",
        });
      }
    }
  }, []);

  const updatePrefs = async (updates: any) => {
    const merged = { ...prefs, ...updates };
    setPrefs(merged);
    try {
      await fetch(`${API_URL}/notification-preferences`, {
        method: "PUT",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
        body: JSON.stringify(updates),
      });
    } catch {}
  };

  const toggleChannelType = (channel: string, type: string) => {
    const updated = { ...prefs[channel], [type]: !prefs[channel]?.[type] };
    updatePrefs({ [channel]: updated });
  };

  const Toggle = ({ checked, onChange }: { checked: boolean; onChange: () => void }) => (
    <label className="relative inline-flex items-center cursor-pointer">
      <input type="checkbox" checked={checked} onChange={onChange} className="sr-only peer" />
      <div className="w-9 h-5 bg-border rounded-full peer peer-checked:bg-primary transition-colors" />
    </label>
  );

  return (
    <div className="min-w-0">
        <Tabs value={tab}>
          <TabsContent value="org-chart">
            <OrchestrationView />
          </TabsContent>

          <TabsContent value="data">
            <div className="space-y-6">
              <SuggestedDocumentsCard
                orgMeta={{
                  organizationName: organization?.name || "",
                  industry: organization?.industry || "",
                  microVertical: organization?.micro_vertical || "",
                  size: organization?.size || "",
                  domain: organization?.domain || "",
                }}
              />
              <YourFilesCard />
            </div>
          </TabsContent>

          <TabsContent value="notifications">
            {loading ? (
              <Card><CardContent className="p-6 text-center text-text-muted">Loading...</CardContent></Card>
            ) : (
              <div className="space-y-4">
                <Card>
                  <CardHeader><CardTitle><Volume2 className="w-4 h-4 inline mr-2" />Sound Alerts</CardTitle></CardHeader>
                  <CardContent>
                    <div className="flex items-center justify-between py-2">
                      <span className="text-sm">Play sound on new notification</span>
                      <Toggle checked={prefs.sound} onChange={() => updatePrefs({ sound: !prefs.sound })} />
                    </div>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle><Mail className="w-4 h-4 inline mr-2" />Email Notifications</CardTitle></CardHeader>
                  <CardContent className="space-y-1">
                    {NOTIF_TYPES.map((t) => (
                      <div key={t.key} className="flex items-center justify-between py-1.5">
                        <span className="text-sm">{t.label}</span>
                        <Toggle checked={prefs.email?.[t.key] ?? true} onChange={() => toggleChannelType("email", t.key)} />
                      </div>
                    ))}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle><Smartphone className="w-4 h-4 inline mr-2" />Push Notifications</CardTitle></CardHeader>
                  <CardContent className="space-y-1">
                    {NOTIF_TYPES.map((t) => (
                      <div key={t.key} className="flex items-center justify-between py-1.5">
                        <span className="text-sm">{t.label}</span>
                        <Toggle checked={prefs.push?.[t.key] ?? true} onChange={() => toggleChannelType("push", t.key)} />
                      </div>
                    ))}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle><Bell className="w-4 h-4 inline mr-2" />In-App Notifications</CardTitle></CardHeader>
                  <CardContent className="space-y-1">
                    {NOTIF_TYPES.map((t) => (
                      <div key={t.key} className="flex items-center justify-between py-1.5">
                        <span className="text-sm">{t.label}</span>
                        <Toggle checked={prefs.in_app?.[t.key] ?? true} onChange={() => toggleChannelType("in_app", t.key)} />
                      </div>
                    ))}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader><CardTitle><MessageSquare className="w-4 h-4 inline mr-2" />Zoho Cliq</CardTitle></CardHeader>
                  <CardContent className="space-y-1">
                    <p className="text-xs text-text-muted mb-2">
                      YesBoss bot messages, plus reminders sent from your own Cliq account. Email and push are unaffected.
                    </p>
                    {CLIQ_TYPES.map((t) => (
                      <div key={t.key} className="flex items-center justify-between py-1.5">
                        <span className="text-sm">{t.label}</span>
                        <Toggle checked={prefs.cliq?.[t.key] ?? DEFAULT_CLIQ_PREFS[t.key]} onChange={() => toggleChannelType("cliq", t.key)} />
                      </div>
                    ))}
                  </CardContent>
                </Card>
              </div>
            )}
          </TabsContent>

          <TabsContent value="integrations">
            <Card>
              <CardHeader>
                <CardTitle><Plug className="w-4 h-4 inline mr-2" /> Zoho Integration</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-sm font-medium">Zoho Mail & Calendar</p>
                    <p className="text-xs text-text-muted mt-1">
                      Connect your Zoho account to sync tasks, use your calendar, give every meeting you book a Zoho Meeting link people can join, and let YesBoss read your CRM.
                    </p>
                  </div>
                  <ZohoConnectButton />
                </div>
                {zohoConnected && (
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <p className="text-sm font-medium">Zoho CRM</p>
                      <p className="text-xs text-text-muted mt-1">
                        {crmEnabled
                          ? "Connected, read-only: YesBoss cannot change anything in your CRM."
                          : "Not connected yet. Reconnect Zoho once to add it, read-only."}
                      </p>
                    </div>
                    {crmEnabled ? (
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-medium border bg-emerald-500/10 text-emerald-400 border-emerald-500/20">CRM connected</span>
                    ) : (
                      <Button variant="secondary" size="sm" onClick={() => void connectZoho()} disabled={zohoConnecting}>Reconnect</Button>
                    )}
                  </div>
                )}
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-sm font-medium">YesBoss Cliq bot (shared)</p>
                    <p className="text-xs text-text-muted mt-1">
                      {cliqStatus?.configured && cliqStatus?.enabled
                        ? `Available for everyone in your company (${cliqStatus.dc || "zoho.com"}, ${cliqStatus.bot || "YesBoss"}). This is not your own Zoho connection.`
                        : cliqStatus?.enabled
                          ? "Bot ID not configured on the server yet"
                          : "Cliq integration is disabled"}
                    </p>
                  </div>
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-medium border ${
                      cliqStatus?.configured && cliqStatus?.enabled
                        ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20"
                        : "bg-gray-500/10 text-gray-400 border-gray-500/20"
                    }`}
                  >
                    {cliqStatus?.configured && cliqStatus?.enabled ? "Bot available" : "Not configured"}
                  </span>
                </div>
                <div className="p-3 rounded-xl bg-surface border border-border/50">
                  <h4 className="text-xs font-medium text-text-muted mb-2">What gets connected?</h4>
                  <ul className="space-y-1 text-xs text-text-muted">
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      Tasks created in yesboss appear in your Zoho Mail To-Do
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      Completing a task in Zoho Mail syncs the status back
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      Your calendar is read to help the AI schedule and recommend
                    </li>
                  </ul>
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle><Plug className="w-4 h-4 inline mr-2" /> Google Integration</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="flex items-center justify-between">
                  <div>
                    <p className="text-sm font-medium">Gmail, Google Tasks & Calendar</p>
                    <p className="text-xs text-text-muted mt-1">
                      Prefer Google? Connect your Gmail to sync tasks to Google Tasks and use your Google Calendar.
                    </p>
                  </div>
                  <GoogleConnectButton />
                </div>
                <div className="p-3 rounded-xl bg-surface border border-border/50">
                  <h4 className="text-xs font-medium text-text-muted mb-2">What gets connected?</h4>
                  <ul className="space-y-1 text-xs text-text-muted">
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      Tasks created in yesboss appear in your Google Tasks (YesBoss list)
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      Completing a task in Google Tasks syncs the status back
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      Your Google Calendar is read to help the AI schedule and recommend
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-primary mt-0.5">&bull;</span>
                      You can connect both Zoho and Google: tasks appear in each To-Do list you connect (your calendar uses Google when both are connected)
                    </li>
                  </ul>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="feedback">
            <Card>
              <CardHeader>
                <CardTitle><MessageSquare className="w-4 h-4 inline mr-2" /> Send Feedback</CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-sm text-text-muted mb-4">
                  We'd love to hear from you! Send us your feedback via email.
                </p>
                <div className="flex gap-3">
                  <Button
                    variant="outline"
                    onClick={() => window.open("mailto:support@yesboss.app?subject=Feedback", "_blank")}
                    className="cursor-pointer"
                  >
                    <Mail className="w-4 h-4 mr-2" /> Gmail
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => window.open("mailto:support@yesboss.app?subject=Feedback", "_blank")}
                    className="cursor-pointer"
                  >
                    <MessageSquare className="w-4 h-4 mr-2" /> Outlook
                  </Button>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="about-you">
            {understandingLoading ? (
              <Card><CardContent className="p-6 text-center text-text-muted">Loading...</CardContent></Card>
            ) : !understanding?.has_data ? (
              <Card>
                <CardHeader>
                  <CardTitle><User className="w-4 h-4 inline mr-2" /> About You</CardTitle>
                </CardHeader>
                <CardContent>
                  <p className="text-sm text-text-muted mb-2">{understanding?.working_style || "Not much learned about how you work yet."}</p>
                  <p className="text-xs text-text-muted/60">Create and complete tasks and goals — YesBoss will learn your working style and suggest improvements.</p>
                </CardContent>
              </Card>
            ) : (
              <div className="space-y-4">
                <Card>
                  <CardHeader><CardTitle><Sparkles className="w-4 h-4 inline mr-2" /> Your working style</CardTitle></CardHeader>
                  <CardContent>
                    <p className="text-sm text-text-muted leading-relaxed">{understanding.working_style}</p>
                  </CardContent>
                </Card>

                {understanding.improvements?.length > 0 && (
                  <Card>
                    <CardHeader><CardTitle><Lightbulb className="w-4 h-4 inline mr-2" /> How you could improve</CardTitle></CardHeader>
                    <CardContent>
                      <ul className="space-y-2">
                        {understanding.improvements.map((tip: string, i: number) => (
                          <li key={i} className="flex items-start gap-2 text-sm text-text-muted">
                            <span className="text-primary mt-0.5">&bull;</span><span>{tip}</span>
                          </li>
                        ))}
                      </ul>
                    </CardContent>
                  </Card>
                )}

                {(understanding.facts?.top_categories?.length > 0 || understanding.facts?.task?.total > 0) && (
                  <Card>
                    <CardHeader><CardTitle><Activity className="w-4 h-4 inline mr-2" /> What this is based on</CardTitle></CardHeader>
                    <CardContent className="space-y-4">
                      {understanding.facts?.top_categories?.length > 0 && (
                        <div>
                          <p className="text-xs font-medium text-text-muted mb-2">Work you do most</p>
                          <div className="flex flex-wrap gap-2">
                            {understanding.facts.top_categories.map((c: { name: string; count: number }, i: number) => (
                              <span key={i} className="text-xs px-2.5 py-1 rounded-full bg-surface border border-border/50 text-text-muted">
                                {c.name} · {c.count}
                              </span>
                            ))}
                          </div>
                        </div>
                      )}
                      {understanding.facts?.task?.total > 0 && (
                        <div>
                          <p className="text-xs font-medium text-text-muted mb-2">Your task pace</p>
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                            <div className="p-2.5 rounded-lg bg-surface border border-border/50">
                              <p className="text-[10px] text-text-muted uppercase tracking-wider">Completed</p>
                              <p className="text-sm font-semibold">{understanding.facts.task.completed}/{understanding.facts.task.total}</p>
                            </div>
                            <div className="p-2.5 rounded-lg bg-surface border border-border/50">
                              <p className="text-[10px] text-text-muted uppercase tracking-wider">Completion rate</p>
                              <p className="text-sm font-semibold">{understanding.facts.task.completion_rate ?? "—"}%</p>
                            </div>
                            <div className="p-2.5 rounded-lg bg-surface border border-border/50">
                              <p className="text-[10px] text-text-muted uppercase tracking-wider">Overdue</p>
                              <p className="text-sm font-semibold">{understanding.facts.task.overdue}</p>
                            </div>
                            <div className="p-2.5 rounded-lg bg-surface border border-border/50">
                              <p className="text-[10px] text-text-muted uppercase tracking-wider">Avg completion</p>
                              <p className="text-sm font-semibold">{understanding.facts.avg_completion_hours ? `~${understanding.facts.avg_completion_hours}h` : "—"}</p>
                            </div>
                          </div>
                        </div>
                      )}
                    </CardContent>
                  </Card>
                )}
              </div>
            )}
          </TabsContent>
        </Tabs>
    </div>
  );
}
