"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { getAuthHeaders } from "@/lib/utils";
import { useAuth } from "@/contexts/AuthContext";
import { useReportStore } from "@/stores/reportStore";
import { useOrgChartStore } from "@/stores/orgChartStore";
import { Card, CardContent, CardHeader, CardTitle, Tabs, TabsList, TabsTrigger, TabsContent, Badge, Button } from "@/components/ui";
import { BarChart3, Download, FileText, TrendingUp, Users, Loader2, RefreshCw, ArrowLeft, User, Upload, X, CheckCircle, Copy, Search } from "lucide-react";
import EmployeeReportCard from "@/components/owners/EmployeeReportCard";
import NeedsAttentionCard from "@/components/owners/NeedsAttentionCard";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

interface ReportSummary {
  total_goals: number;
  active_goals: number;
  completed_goals: number;
  total_tasks: number;
  completed_tasks: number;
  pending_tasks: number;
  in_progress_tasks: number;
}

interface EmployeeReportData {
  employee_email: string;
  employee_name: string;
  department: string;
  period: string;
  generated_at: string;
  metrics: {
    total_tasks: number;
    completed_tasks: number;
    pending_tasks: number;
    in_progress_tasks: number;
    overdue_tasks: number;
    completion_rate: number;
    avg_completion_hours: number;
    goals_touched: number;
  };
  ai_feedback: string;
}

export default function ReportsPage() {
  const router = useRouter();
  const { user, role } = useAuth();
  const isOwner = role === "owner";
  const { generateReport, downloadReport, template, templateLoading, templateUploading, placeholders, fetchTemplate, uploadTemplate, deleteTemplate, fetchPlaceholders } = useReportStore();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [showPlaceholders, setShowPlaceholders] = useState(false);
  const [copiedKey, setCopiedKey] = useState("");

  // the template needs the code name ({{org_name}}), so it is copied for the person instead of being shown
  const copyPlaceholder = async (key: string) => {
    try {
      await navigator.clipboard.writeText(`{{${key}}}`);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((cur) => (cur === key ? "" : cur)), 1500);
    } catch {
      setMessage({ kind: "error", text: "Could not copy. Type {{" + key + "}} into your template by hand." });
    }
  };
  const [message, setMessage] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [summary, setSummary] = useState<ReportSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [orgId, setOrgId] = useState<string>("");

  const [employeeReports, setEmployeeReports] = useState<EmployeeReportData[]>([]);
  const [empReportsLoading, setEmpReportsLoading] = useState(false);
  const [genSingleLoading, setGenSingleLoading] = useState(false);
  const [empQuery, setEmpQuery] = useState("");
  // "All employees" builds one report at a time (a few in parallel) so cards appear as they finish
  const [batch, setBatch] = useState<{ done: number; total: number; failed: string[] } | null>(null);

  // goals and tasks are listed per organisation; the backend refuses a request without one
  const fetchSummary = async (org: string) => {
    setLoading(true);
    try {
      const query = `?organization_id=${encodeURIComponent(org)}`;
      const [goalsRes, tasksRes] = await Promise.all([
        fetch(`${API_URL}/goals${query}`, { headers: getAuthHeaders() }),
        fetch(`${API_URL}/tasks${query}`, { headers: getAuthHeaders() }),
      ]);
      if (!goalsRes.ok || !tasksRes.ok) throw new Error("Could not load goals and tasks");
      const goalsData = await goalsRes.json();
      const tasksData = await tasksRes.json();

      const goals = goalsData.goals || [];
      const tasks = tasksData.tasks || [];

      setSummary({
        total_goals: goals.length,
        active_goals: goals.filter((g: any) => g.status === "active").length,
        completed_goals: goals.filter((g: any) => g.status === "completed").length,
        total_tasks: tasks.length,
        completed_tasks: tasks.filter((t: any) => t.status === "completed").length,
        pending_tasks: tasks.filter((t: any) => t.status === "pending").length,
        in_progress_tasks: tasks.filter((t: any) => t.status === "in_progress").length,
      });
    } catch {
      setSummary(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetch(`${API_URL}/organizations/me`, { headers: getAuthHeaders() })
      .then((r) => r.json())
      .then((data) => {
        const id: string | undefined = data.organization?.id ?? data.id ?? data._id ?? data.organization?._id;
        if (id) {
          setOrgId(id);
          void fetchSummary(id);
          void fetchTemplate(id);
          void fetchPlaceholders();
        } else {
          setLoading(false);
        }
      })
      .catch(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleGenerate = async () => {
    setGenerating(true);
    setMessage(null);
    try {
      // a saved custom template is used automatically; its report is a Word file
      const report = await generateReport("weekly", orgId || undefined, !!template);
      if (report.template_used) {
        await downloadReport(report.id, "docx");
        setMessage({ kind: "ok", text: `Your report is ready. It follows "${template?.filename}" and was downloaded as a Word file.` });
      } else {
        await downloadReport(report.id, "pdf");
        setMessage({
          kind: "ok",
          text: template ? "Your template could not be filled, so the standard report was downloaded as a PDF." : "Your report is ready and was downloaded as a PDF.",
        });
      }
    } catch (e) {
      setMessage({ kind: "error", text: e instanceof Error && e.message ? e.message : "Could not generate the report" });
    } finally {
      setGenerating(false);
    }
  };

  const handleTemplateFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file || !orgId) return;
    if (!file.name.toLowerCase().endsWith(".docx")) {
      setMessage({ kind: "error", text: "Only .docx files can be used as a template." });
      return;
    }
    try {
      await uploadTemplate(orgId, file);
      setMessage({ kind: "ok", text: `"${file.name}" is saved. Generate Report will use it from now on.` });
    } catch (err) {
      setMessage({ kind: "error", text: err instanceof Error && err.message ? err.message : "Could not upload the template" });
    }
  };

  const handleRemoveTemplate = async () => {
    if (!orgId) return;
    await deleteTemplate(orgId);
    setMessage({ kind: "ok", text: "Template removed. Generate Report will make the standard report." });
  };

  /** One person's weekly report. Gives up after a minute so a slow answer never leaves the page waiting for ever. */
  const requestEmployeeReport = async (email: string): Promise<EmployeeReportData> => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 60000);
    try {
      const res = await fetch(`${API_URL}/reports/generate/employee`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...getAuthHeaders() },
        body: JSON.stringify({ period: "weekly", organization_id: orgId || undefined, employee_email: email }),
        signal: controller.signal,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || "Could not generate the report");
      }
      const data = await res.json();
      if (!data.report) throw new Error("The report came back empty");
      return data.report as EmployeeReportData;
    } finally {
      clearTimeout(timer);
    }
  };

  const addEmployeeReport = (report: EmployeeReportData) =>
    setEmployeeReports((prev) => {
      const at = prev.findIndex((r) => r.employee_email.toLowerCase() === report.employee_email.toLowerCase());
      if (at === -1) return [...prev, report];
      const next = [...prev];
      next[at] = report;
      return next;
    });

  /** Builds the reports for these people, four at a time, adding each card as soon as it is ready. */
  const runBatch = async (emails: string[]) => {
    setEmpReportsLoading(true);
    setMessage(null);
    setBatch({ done: 0, total: emails.length, failed: [] });
    let next = 0;
    const worker = async () => {
      while (next < emails.length) {
        const email = emails[next++];
        try {
          addEmployeeReport(await requestEmployeeReport(email));
          setBatch((b) => (b ? { ...b, done: b.done + 1 } : b));
        } catch {
          setBatch((b) => (b ? { ...b, done: b.done + 1, failed: [...b.failed, email] } : b));
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(4, emails.length) }, worker));
    setEmpReportsLoading(false);
  };

  const handleGenerateEmployeeReports = async () => {
    setMessage(null);
    setEmpReportsLoading(true);
    try {
      if (orgId) await useOrgChartStore.getState().fetchOrgMembers(orgId);
      const emails = Array.from(new Set(useOrgChartStore.getState().members.map((m) => (m.email || "").trim().toLowerCase()).filter(Boolean)));
      if (emails.length === 0) {
        setMessage({ kind: "error", text: "No employees found in your organization." });
        setEmpReportsLoading(false);
        return;
      }
      setEmployeeReports([]);
      await runBatch(emails);
    } catch {
      setMessage({ kind: "error", text: "Could not load your employees. Please try again." });
      setEmpReportsLoading(false);
    }
  };

  const handleGenerateMyReport = async () => {
    setGenSingleLoading(true);
    setMessage(null);
    try {
      addEmployeeReport(await requestEmployeeReport(user?.email || ""));
    } catch (e) {
      setMessage({ kind: "error", text: e instanceof Error && e.message ? e.message : "Could not reach the server" });
    } finally {
      setGenSingleLoading(false);
    }
  };

  const shownEmployees = employeeReports
    .filter((r) => {
      const q = empQuery.trim().toLowerCase();
      return !q || [r.employee_name, r.department, r.employee_email].some((v) => (v || "").toLowerCase().includes(q));
    })
    .sort((a, b) => a.employee_name.localeCompare(b.employee_name));

  const metrics = summary ? [
    { label: "Active Goals", value: summary.active_goals, total: summary.total_goals, icon: TrendingUp, color: "text-blue-400" },
    { label: "Completed Tasks", value: summary.completed_tasks, total: summary.total_tasks, icon: Users, color: "text-green-400" },
    { label: "In Progress", value: summary.in_progress_tasks, total: summary.total_tasks, icon: BarChart3, color: "text-yellow-400" },
    { label: "Pending", value: summary.pending_tasks, total: summary.total_tasks, icon: FileText, color: "text-gray-400" },
  ] : [];

  return (
    <>
      <div className="max-w-5xl mx-auto">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4 sm:mb-6">
          <div className="flex items-center gap-3">
            <button onClick={() => router.push("/dashboard/notifications")} className="p-2 rounded-lg hover:bg-surface text-text-muted hover:text-foreground transition-colors cursor-pointer">
              <ArrowLeft className="w-5 h-5" />
            </button>
            <div>
              <h1 className="text-2xl font-bold">Reports</h1>
              <p className="text-sm text-text-muted mt-1">
                {summary ? `${summary.total_goals} goals, ${summary.total_tasks} tasks` : "Organization overview"}
              </p>
            </div>
          </div>
          <div className="flex w-full items-center gap-2 sm:w-auto">
            <button
              onClick={() => orgId && void fetchSummary(orgId)}
              aria-label="Refresh"
              className="p-2 rounded-lg hover:bg-surface text-text-muted hover:text-foreground transition-colors cursor-pointer"
            >
              <RefreshCw className="w-4 h-4" />
            </button>
            <input ref={fileInputRef} type="file" accept=".docx" onChange={handleTemplateFile} className="hidden" />
            {templateLoading && !template ? (
              <Loader2 className="w-4 h-4 animate-spin text-text-muted" />
            ) : template ? (
              <span className="flex min-w-0 flex-1 items-center gap-1.5 rounded-xl border-2 border-outline bg-surface px-3 py-2 text-sm font-medium sm:max-w-[16rem] sm:flex-none" title={template.filename}>
                <CheckCircle className="w-4 h-4 flex-shrink-0 text-emerald-400" />
                <span className="truncate">{template.filename}</span>
                <button
                  type="button"
                  onClick={handleRemoveTemplate}
                  disabled={templateUploading}
                  aria-label="Remove custom template"
                  className="flex-shrink-0 rounded-md p-0.5 text-text-muted hover:text-rose-400 cursor-pointer disabled:opacity-50"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={templateUploading || !orgId}
                className="flex flex-1 items-center justify-center gap-2 px-3 py-2 rounded-xl border-2 border-outline bg-surface hover:bg-surface-light transition-colors text-sm font-medium cursor-pointer disabled:opacity-50 sm:flex-none sm:px-4"
              >
                {templateUploading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Upload className="w-4 h-4" />}
                {templateUploading ? "Uploading..." : "Custom template"}
              </button>
            )}
            <button
              onClick={handleGenerate}
              disabled={generating}
              className="flex flex-1 items-center justify-center gap-2 px-3 py-2 rounded-xl bg-primary/10 text-primary hover:bg-primary/20 transition-colors text-sm font-medium cursor-pointer disabled:opacity-50 sm:flex-none sm:px-4"
            >
              {generating ? <Loader2 className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
              {generating ? "Generating..." : "Generate Report"}
            </button>
          </div>
        </div>

        <div className="mb-4 -mt-3 text-right">
          <button type="button" onClick={() => setShowPlaceholders((v) => !v)} className="text-xs text-primary hover:underline cursor-pointer">
            {showPlaceholders ? "Hide" : "View"} template placeholders
          </button>
          {showPlaceholders && (
            <div className="mt-2 max-h-44 space-y-1 overflow-y-auto rounded-xl border-2 border-outline bg-surface p-3 text-left">
              <p className="text-xs text-text-muted mb-1">Click a name to copy it, then paste it into your .docx. It is filled in when you generate a report.</p>
              {placeholders.length === 0 && <p className="text-xs text-text-muted">No placeholders available.</p>}
              {placeholders.map((ph) => (
                <button
                  key={ph.key}
                  type="button"
                  onClick={() => void copyPlaceholder(ph.key)}
                  className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-surface-light"
                >
                  <span>{ph.description}</span>
                  <span className="flex flex-shrink-0 items-center gap-1 text-xs text-text-muted">
                    {copiedKey === ph.key ? (
                      <>
                        <CheckCircle className="h-3.5 w-3.5 text-emerald-400" /> Copied
                      </>
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>

        {message && (
          <p
            role={message.kind === "error" ? "alert" : "status"}
            className={`mb-4 rounded-xl border-2 px-4 py-3 text-sm font-semibold ${message.kind === "error" ? "border-rose-500/40 text-rose-400" : "border-emerald-500/40 text-emerald-400"}`}
          >
            {message.text}
          </p>
        )}

        {isOwner && orgId && <NeedsAttentionCard orgId={orgId} />}

        {loading ? (
          <div className="flex items-center justify-center py-16">
            <Loader2 className="w-6 h-6 animate-spin text-text-muted" />
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 mb-5 sm:mb-6">
              {metrics.map((m, i) => (
                <Card key={i}>
                  <CardContent className="p-3 sm:p-4">
                    <div className="flex items-center justify-between mb-1 sm:mb-2">
                      <m.icon className={`w-4 h-4 sm:w-5 sm:h-5 ${m.color}`} />
                      <span className="text-xs text-text-muted">of {m.total}</span>
                    </div>
                    <p className="text-xl sm:text-2xl font-bold">{m.value}</p>
                    <p className="text-xs text-text-muted mt-1">{m.label}</p>
                  </CardContent>
                </Card>
              ))}
            </div>

            <Tabs defaultValue="overview">
              <TabsList className="mb-4 max-w-full overflow-x-auto no-scrollbar">
                <TabsTrigger value="overview">Overview</TabsTrigger>
                <TabsTrigger value="goals">Goals Breakdown</TabsTrigger>
                <TabsTrigger value="tasks">Tasks Breakdown</TabsTrigger>
                <TabsTrigger value="employees">Employee Reports</TabsTrigger>
              </TabsList>

              <TabsContent value="overview">
                <Card>
                  <CardHeader>
                    <CardTitle>Performance Summary</CardTitle>
                  </CardHeader>
                  <CardContent>
                    {summary ? (
                      <div className="space-y-4">
                        <div>
                          <div className="flex justify-between text-sm mb-1">
                            <span>Goals Progress</span>
                            <span>{summary.completed_goals}/{summary.total_goals} completed</span>
                          </div>
                          <div className="h-2 rounded-full bg-border overflow-hidden">
                            <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${summary.total_goals ? (summary.completed_goals / summary.total_goals) * 100 : 0}%` }} />
                          </div>
                        </div>
                        <div>
                          <div className="flex justify-between text-sm mb-1">
                            <span>Tasks Progress</span>
                            <span>{summary.completed_tasks}/{summary.total_tasks} completed</span>
                          </div>
                          <div className="h-2 rounded-full bg-border overflow-hidden">
                            <div className="h-full rounded-full bg-green-500 transition-all" style={{ width: `${summary.total_tasks ? (summary.completed_tasks / summary.total_tasks) * 100 : 0}%` }} />
                          </div>
                        </div>
                        <div>
                          <div className="flex justify-between text-sm mb-1">
                            <span>In Progress</span>
                            <span>{summary.in_progress_tasks}/{summary.total_tasks}</span>
                          </div>
                          <div className="h-2 rounded-full bg-border overflow-hidden">
                            <div className="h-full rounded-full bg-yellow-500 transition-all" style={{ width: `${summary.total_tasks ? (summary.in_progress_tasks / summary.total_tasks) * 100 : 0}%` }} />
                          </div>
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm text-text-muted">No data available</p>
                    )}
                  </CardContent>
                </Card>
              </TabsContent>

              <TabsContent value="goals">
                <Card>
                  <CardContent className="p-4">
                    {summary ? (
                      <div className="space-y-3">
                        <div className="flex justify-between items-center py-2 border-b border-border">
                          <span className="text-sm font-medium">Status</span>
                          <span className="text-sm font-medium">Count</span>
                        </div>
                        <div className="flex justify-between items-center">
                          <span className="text-sm">Active</span>
                          <Badge variant="default">{summary.active_goals}</Badge>
                        </div>
                        <div className="flex justify-between items-center">
                          <span className="text-sm">Completed</span>
                          <Badge variant="secondary">{summary.completed_goals}</Badge>
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm text-text-muted py-4">No goals data</p>
                    )}
                  </CardContent>
                </Card>
              </TabsContent>

              <TabsContent value="tasks">
                <Card>
                  <CardContent className="p-4">
                    {summary ? (
                      <div className="space-y-3">
                        <div className="flex justify-between items-center py-2 border-b border-border">
                          <span className="text-sm font-medium">Status</span>
                          <span className="text-sm font-medium">Count</span>
                        </div>
                        <div className="flex justify-between items-center">
                          <span className="text-sm">Pending</span>
                          <Badge variant="secondary">{summary.pending_tasks}</Badge>
                        </div>
                        <div className="flex justify-between items-center">
                          <span className="text-sm">In Progress</span>
                          <Badge variant="default">{summary.in_progress_tasks}</Badge>
                        </div>
                        <div className="flex justify-between items-center">
                          <span className="text-sm">Completed</span>
                          <Badge variant="secondary">{summary.completed_tasks}</Badge>
                        </div>
                      </div>
                    ) : (
                      <p className="text-sm text-text-muted py-4">No tasks data</p>
                    )}
                  </CardContent>
                </Card>
              </TabsContent>

              <TabsContent value="employees">
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative min-w-[10rem] flex-1">
                      <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-text-muted" />
                      <input
                        type="text"
                        value={empQuery}
                        onChange={(e) => setEmpQuery(e.target.value)}
                        placeholder="Search people"
                        aria-label="Search employee reports"
                        className="h-10 w-full rounded-xl border-2 border-outline bg-surface pl-9 pr-3 text-sm outline-none placeholder:text-text-muted"
                      />
                    </div>
                    <Button onClick={handleGenerateMyReport} disabled={genSingleLoading} variant="outline" size="sm" className="cursor-pointer">
                      {genSingleLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <User className="w-4 h-4" />}
                      {genSingleLoading ? "Generating..." : "My report"}
                    </Button>
                    {isOwner && (
                      <Button onClick={handleGenerateEmployeeReports} disabled={empReportsLoading} size="sm" className="cursor-pointer">
                        {empReportsLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Users className="w-4 h-4" />}
                        {empReportsLoading ? "Generating..." : "All employees"}
                      </Button>
                    )}
                  </div>

                  {batch && empReportsLoading && (
                    <div role="status" className="rounded-xl border-2 border-outline bg-surface px-3 py-2.5">
                      <div className="mb-1.5 flex justify-between text-xs font-semibold">
                        <span>Generating reports...</span>
                        <span>{batch.done} of {batch.total}</span>
                      </div>
                      <div className="h-2 overflow-hidden rounded-full bg-border">
                        <div className="h-full rounded-full bg-primary transition-all duration-300" style={{ width: `${batch.total ? (batch.done / batch.total) * 100 : 0}%` }} />
                      </div>
                    </div>
                  )}

                  {batch && !empReportsLoading && batch.failed.length > 0 && (
                    <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-xl border-2 border-rose-500/40 px-3 py-2.5 text-sm text-rose-400">
                      <span>
                        {batch.failed.length} report{batch.failed.length === 1 ? "" : "s"} could not be made.
                      </span>
                      <button type="button" onClick={() => void runBatch(batch.failed)} className="cursor-pointer rounded-lg border-2 border-rose-500/40 px-3 py-1 text-xs font-bold hover:bg-rose-500/10">
                        Try again
                      </button>
                    </div>
                  )}

                  {employeeReports.length === 0 ? (
                    !empReportsLoading && (
                      <div className="flex flex-col items-center justify-center py-12 text-center">
                        <User className="w-10 h-10 text-text-muted/40 mb-3" />
                        <p className="text-sm text-text-muted">No employee reports yet</p>
                        <p className="text-xs text-text-muted/60 mt-1">{isOwner ? "Make a report for yourself or for everyone" : "Tap My report to see how your week went"}</p>
                      </div>
                    )
                  ) : shownEmployees.length === 0 ? (
                    <p className="py-8 text-center text-sm text-text-muted">No one matches that search.</p>
                  ) : (
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                      {shownEmployees.map((r) => (
                        <EmployeeReportCard key={r.employee_email} report={r} />
                      ))}
                    </div>
                  )}
                </div>
              </TabsContent>
            </Tabs>
          </>
        )}
      </div>
    </>
  );
}
