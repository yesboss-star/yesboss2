"use client";

import { BrandLogo } from "@/components/BrandLogo";
import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { useOrganizationStore } from "@/stores/organizationStore";
import {
  ArrowRight,
  User,
  Users,
  Building2,
  MessageSquare,
  CheckCircle,
  ArrowLeft,
  Loader2,
  Sparkles,
  Search,
  X,
} from "lucide-react";
import Link from "next/link";
import { isSafeRedirect } from "@/lib/safeRedirect";
import { LANDING_PATH } from "@/lib/landing";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

const GENERIC_TITLES = new Set([
  "employee", "staff", "team member", "member",
  "temp", "temporary", "contractor", "freelancer",
  "worker", "personnel", "new hire",
]);

type EmployeeStep = "department" | "org-detect" | "manager";

interface Employee {
  _id: string;
  full_name: string;
  email: string;
  role: string;
  department: string;
  departments?: string[];
  manager_id?: string;
  manager_email?: string;
}

/** The most departments one person can have (the server keeps five). */
const MAX_DEPARTMENTS = 5;

export default function EmployeeOnboarding() {
  const { user, signOut, refreshRole } = useAuth();
  const [switchingToOwner, setSwitchingToOwner] = useState(false);
  const [ownerSwitchError, setOwnerSwitchError] = useState("");
  const { setOrganization } = useOrganizationStore();
  const router = useRouter();

  // "I'm the owner": the account becomes an owner account right now (not only once the company exists), then company setup starts.
  const handleImTheOwner = async () => {
    if (switchingToOwner) return;
    setSwitchingToOwner(true);
    setOwnerSwitchError("");
    try {
      const res = await fetch(`${API_URL}/auth/become-owner`, { method: "POST" });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data?.detail || "switch failed");
      }
      await refreshRole(); // fresh role from the backend into the app and the saved sign-in details
      try {
        const saved = JSON.parse(localStorage.getItem("yesboss_user") || "{}");
        const updated = { ...saved, role: "owner" };
        localStorage.setItem("yesboss_user", JSON.stringify(updated));
        localStorage.setItem("yesboss_role", "owner");
        document.cookie = `yesboss_user=${encodeURIComponent(JSON.stringify(updated))}; path=/; max-age=86400; SameSite=Lax`;
      } catch { /* storage unavailable */ }
      router.push(`/onboarding/owner?email=${encodeURIComponent(user?.email || "")}&name=${encodeURIComponent(user?.displayName || "")}`);
    } catch (err) {
      setOwnerSwitchError(err instanceof Error && err.message !== "switch failed" ? err.message : "We could not switch your account just now. Please try again.");
      setSwitchingToOwner(false);
    }
  };
  const [step, setStep] = useState<EmployeeStep>("org-detect");
  const [loading, setLoading] = useState(false);

  const [empData, setEmpData] = useState({
    department: "",
    departments: [] as string[],
    role: "",
    managerId: "",
    managerName: "",
    subordinates: [] as string[],
    orgName: "",
    orgDomain: "",
    orgId: "",
  });

  const [aiSuggestions, setAiSuggestions] = useState<string[]>([]);
  const [managerSearch, setManagerSearch] = useState("");
  const [managerResults, setManagerResults] = useState<Employee[]>([]);
  const [managerAutoFetched, setManagerAutoFetched] = useState(false);
  const [allOrgMembers, setAllOrgMembers] = useState<Employee[]>([]);
  const [subordinateSearch, setSubordinateSearch] = useState("");
  const [subordinateResults, setSubordinateResults] = useState<Employee[]>([]);
  const [roleSuggestions, setRoleSuggestions] = useState<string[]>([]);
  const [showRoleSuggestions, setShowRoleSuggestions] = useState(false);
  const [selectedSubordinates, setSelectedSubordinates] = useState<Employee[]>([]);
  // true once the company lookup for this email has finished (so "not found" is not shown while still checking)
  const [detectDone, setDetectDone] = useState(false);
  const [saveError, setSaveError] = useState("");
  interface PersonaQuestion {
    question: string;
    options: string[];
    time_estimate: number;
    need_more_time: boolean;
    question_number: number;
  }
  const [currentQuestion, setCurrentQuestion] = useState<PersonaQuestion | null>(null);
  const [personaLoading, setPersonaLoading] = useState(false);
  const [personaAnswers, setPersonaAnswers] = useState<{question: string; answer: string}[]>([]);
  const [customAnswer, setCustomAnswer] = useState("");
  const [showCustomInput, setShowCustomInput] = useState(false);
  const [showMoreTime, setShowMoreTime] = useState(false);
  const [isRedirecting, setIsRedirecting] = useState(false);

  const steps = [
    { id: "org-detect", label: "Organization", icon: Building2 },
    { id: "department", label: "Department", icon: User },
    { id: "manager", label: "Reporting", icon: Users },
  ];

  const currentStepIndex = steps.findIndex((s) => s.id === step);

  useEffect(() => {
    const fetchAISuggestions = async () => {
      try {
        const res = await fetch(`${API_URL}/intelligence/department-suggestions`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ 
            email: user?.email, 
            role: empData.role || undefined 
          }),
        });
        if (res.ok) {
          const data = await res.json();
          if (data.suggestions?.length) {
            setAiSuggestions(data.suggestions);
          }
        }
      } catch {
        setAiSuggestions([
          "Engineering",
          "Marketing",
          "Sales",
          "Operations",
          "Finance",
          "Human Resources",
        ]);
      }
    };
    if (user?.email || empData.role) {
      fetchAISuggestions();
    }
  }, [user?.email, empData.role]);

  // Departments: pick as many as apply (up to five). The first one picked is the main department.
  // `department` keeps the same list as plain text ("Sales, Operations") for the AI questions that read it.
  const [customDept, setCustomDept] = useState("");
  const setDepartments = (list: string[]) => setEmpData((d) => ({ ...d, departments: list, department: list.join(", ") }));
  const hasDept = (name: string) => empData.departments.some((x) => x.toLowerCase() === name.toLowerCase());
  const toggleDept = (name: string) => {
    if (hasDept(name)) setDepartments(empData.departments.filter((x) => x.toLowerCase() !== name.toLowerCase()));
    else if (empData.departments.length < MAX_DEPARTMENTS) setDepartments([...empData.departments, name]);
  };
  const addCustomDept = () => {
    const name = customDept.trim().replace(/[,;|]+/g, " ").replace(/\s+/g, " ");
    if (name && !hasDept(name) && empData.departments.length < MAX_DEPARTMENTS) setDepartments([...empData.departments, name]);
    setCustomDept("");
  };

  const searchManagers = async (query: string) => {
    setManagerSearch(query);
    if (query.length < 1) {
      // Show all org members when query is empty
      if (allOrgMembers.length > 0) {
        setManagerResults(allOrgMembers);
      } else {
        setManagerResults([]);
      }
      return;
    }
    try {
      const res = await fetch(`${API_URL}/org-chart/members/search?q=${encodeURIComponent(query)}&organization_id=${empData.orgId}`);
      if (res.ok) {
        const data = await res.json();
        setManagerResults(data.members || []);
      }
    } catch {
      setManagerResults([]);
    }
  };

  const fetchRoleSuggestions = async (query: string) => {
    if (query.length < 1) {
      setRoleSuggestions([]);
      setShowRoleSuggestions(false);
      return;
    }
    try {
      const res = await fetch(`${API_URL}/org-chart/role-suggestions?q=${encodeURIComponent(query)}&organization_id=${empData.orgId}`);
      if (res.ok) {
        const data = await res.json();
        setRoleSuggestions(data.suggestions || []);
        setShowRoleSuggestions(data.suggestions?.length > 0);
      }
    } catch {
      setRoleSuggestions([]);
    }
  };

  const searchSubordinates = async (query: string) => {
    setSubordinateSearch(query);
    if (query.length < 2) {
      setSubordinateResults([]);
      return;
    }
    try {
      const res = await fetch(`${API_URL}/org-chart/members/search?q=${encodeURIComponent(query)}&organization_id=${empData.orgId}`);
      if (res.ok) {
        const data = await res.json();
        setSubordinateResults(data.members || []);
      }
    } catch {
      setSubordinateResults([]);
    }
  };

  const fetchOrgChartData = async (orgId: string) => {
    if (!user?.email || !orgId) return;
    try {
      const res = await fetch(`${API_URL}/org-chart/members?organization_id=${orgId}`);
      if (res.ok) {
        const data = await res.json();
        const members: (Employee & { manager_email?: string })[] = data.members || [];
        const currentMember = members.find(
          (m) => m.email?.toLowerCase() === user.email?.toLowerCase()
        );
        if (!currentMember) return;

        const updates: Partial<typeof empData> = {};

        if (currentMember.department) {
          const saved = [currentMember.department, ...(currentMember.departments || [])].filter((d, i, all) => d && all.findIndex((x) => x.toLowerCase() === d.toLowerCase()) === i).slice(0, MAX_DEPARTMENTS);
          updates.departments = saved;
          updates.department = saved.join(", ");
        }

        const memberRole = currentMember.role || (currentMember as any).title;
        if (memberRole && typeof memberRole === "string" && !GENERIC_TITLES.has(memberRole.toLowerCase().trim())) {
          updates.role = memberRole;
          fetch(`${API_URL}/org-chart/role-register?role=${encodeURIComponent(memberRole)}`, { method: "POST" }).catch(() => {});
        }

        if (currentMember.manager_email) {
          const managerMember = members.find(
            (m) => m.email?.toLowerCase() === currentMember.manager_email?.toLowerCase()
          );
          if (managerMember) {
            updates.managerId = managerMember._id;
            updates.managerName = managerMember.full_name;
            setManagerSearch(managerMember.full_name);
            setManagerResults([]);
          }
        }

        const directReports = members.filter(
          (m) => m.email?.toLowerCase() !== user.email?.toLowerCase() &&
            m.manager_email?.toLowerCase() === user.email?.toLowerCase()
        );
        if (directReports.length > 0) {
          updates.subordinates = directReports.map((m) => m._id);
          setSelectedSubordinates(directReports);
        }

        setEmpData((prev) => ({ ...prev, ...updates }));
      }
    } catch {
    }
  };

  // `subordinates` is passed in because the value just chosen is not in `empData` yet when this runs straight after setEmpData.
  const goToDashboard = async (subordinates?: string[]) => {
    if (isRedirecting) return;
    setIsRedirecting(true);
    const refusal = await saveEmployeePersona(subordinates);
    if (refusal) {
      setSaveError(refusal);
      setIsRedirecting(false);
      return;
    }
    if (empData.orgName) {
      setOrganization({
        id: empData.orgId || Math.random().toString(36).substring(2, 9),
        name: empData.orgName,
        domain: empData.orgDomain,
        industry: "",
        size: "",
        createdAt: new Date().toISOString(),
      });
    }
    // Respect pending deep-link redirect if present
    let redirect: string | null = null;
    try {
      const params = new URLSearchParams(window.location.search);
      redirect = params.get("redirect") || localStorage.getItem("yesboss_pending_redirect");
    } catch {}
    if (isSafeRedirect(redirect)) {
      try { localStorage.removeItem("yesboss_pending_redirect"); } catch {}
      router.push(redirect);
    } else {
      router.push(LANDING_PATH);
    }
  };

  const generateNextQuestion = async (answers: {question: string; answer: string}[]) => {
    setPersonaLoading(true);
    try {
      const res = await fetch(`${API_URL}/chatbot/employee-persona/generate-question`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          department: empData.department,
          role: empData.role,
          manager_name: empData.managerName,
          organization_name: empData.orgName,
          previous_answers: answers,
          question_count: answers.length,
          more_time_agreed: false,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.question) {
          setCurrentQuestion(data);
          setShowCustomInput(false);
          setCustomAnswer("");
        }
      }
    } catch {
    } finally {
      setPersonaLoading(false);
    }
  };

  const handlePersonaAnswer = async (answer: string) => {
    const answeredQuestion = currentQuestion;
    const updatedAnswers = [...personaAnswers, { question: answeredQuestion?.question || "", answer }];
    setPersonaAnswers(updatedAnswers);
    setCurrentQuestion(null);

    if (answeredQuestion?.need_more_time && !showMoreTime) {
      setShowMoreTime(true);
    } else {
      await generateNextQuestion(updatedAnswers);
    }
  };

  const handleMoreTimeContinue = async () => {
    setShowMoreTime(false);
    setPersonaLoading(true);
    try {
      const res = await fetch(`${API_URL}/chatbot/employee-persona/generate-question`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          department: empData.department,
          role: empData.role,
          manager_name: empData.managerName,
          organization_name: empData.orgName,
          previous_answers: personaAnswers,
          question_count: personaAnswers.length,
          more_time_agreed: true,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        if (data.question) {
          setCurrentQuestion(data);
          setShowCustomInput(false);
          setCustomAnswer("");
        }
      }
    } catch {
    } finally {
      setPersonaLoading(false);
    }
  };

  const handleMoreTimeSkip = async () => {
    setShowMoreTime(false);
    await goToDashboard();
  };

  // Returns the server's refusal message (e.g. not on this company's team), or "" when saved / on a network error.
  const saveEmployeePersona = async (subordinates?: string[]): Promise<string> => {
    try {
      const userMessages = personaAnswers.map((a) => a.answer);

      const res = await fetch(`${API_URL}/employees/persona`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: user?.email,
          organization_id: empData.orgId || undefined,
          department: empData.departments[0] || empData.department,
          departments: empData.departments.length ? empData.departments : undefined,
          role: empData.role,
          manager_id: empData.managerId || undefined,
          subordinate_ids: subordinates ?? empData.subordinates,
          preferences: userMessages,
          communication_style: userMessages[0] || "default",
          workflow_challenges: userMessages[1] || "",
          tools_preferred: userMessages[2] || "",
        }),
      });

      if (res.status === 403 || res.status === 409) {
        let detail = "";
        try { detail = (await res.json())?.detail || ""; } catch {}
        return typeof detail === "string" && detail
          ? detail
          : "You are not on this company's team yet. Ask the company owner to add you.";
      }

      // Register custom role if user entered one not in the common list
      if (empData.role && !GENERIC_TITLES.has(empData.role.toLowerCase().trim())) {
        fetch(`${API_URL}/org-chart/role-register?role=${encodeURIComponent(empData.role)}`, {
          method: "POST",
        }).catch(() => {});
      }
    } catch {
    }
    return "";
  };

  useEffect(() => {
    if (step === "org-detect" && !empData.orgId && user?.email) {
      const runDetect = async () => {
        setLoading(true);
        try {
          const email = user.email || "";
          // the owner-flow "Go to app" button passes the company's domain, which matters when the invitee uses a personal email
          const wantedDomain = new URLSearchParams(window.location.search).get("domain") || "";
          const domain = wantedDomain || email.split("@")[1] || "";

          let found: { _id: string; name: string; domain?: string } | null = null;
          const res = await fetch(`${API_URL}/organizations/by-domain/${domain}`);
          if (res.ok) {
            found = (await res.json()).organization || null;
          }
          if (!found) {
            // someone the owner added to the team with an address on another domain (e.g. a personal one):
            // the company still lists them, so look it up by their own address
            const mine = await fetch(`${API_URL}/organizations/me`);
            if (mine.ok) {
              found = (await mine.json()).organization || null;
            }
          }
          const org = found;
          if (org) {
            setEmpData((prev) => ({
              ...prev,
              orgName: org.name,
              orgDomain: org.domain || domain,
              orgId: org._id,
            }));
            fetchOrgChartData(org._id);
          }
        } catch {
        } finally {
          setLoading(false);
          setDetectDone(true);
        }
      };
      runDetect();
    }
  }, [step, user?.email]);

  useEffect(() => {
    if (step === "manager" && empData.orgId && !managerAutoFetched) {
      const fetchAllMembers = async () => {
        try {
          const res = await fetch(`${API_URL}/org-chart/members?organization_id=${empData.orgId}`);
          if (res.ok) {
            const data = await res.json();
            const members = data.members || [];
            setAllOrgMembers(members);
            setManagerResults(members);
            setManagerAutoFetched(true);
          }
        } catch {}
      };
      fetchAllMembers();
    }
  }, [step, empData.orgId, managerAutoFetched]);

  const companyNotFound = step === "org-detect" && detectDone && !loading && !empData.orgId;

  return (
    <div className="min-h-screen bg-background">
      <header className="border-b border-border">
        <div className="max-w-7xl mx-auto px-6 py-4 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2 cursor-pointer">
            <BrandLogo className="h-8" />
          </Link>

          <div className="flex items-center gap-4">
            <span className="text-sm text-text-muted">
              {user?.email || (user as any)?.phone}
            </span>
            <button
              onClick={signOut}
              className="text-sm text-text-muted hover:text-foreground transition-colors cursor-pointer"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <div className="max-w-7xl mx-auto px-6 py-8">
        {saveError && (
          <div className="max-w-xl mx-auto mb-6 p-4 rounded-xl border border-red-500/40 bg-red-500/10 text-sm text-red-400">
            {saveError}
          </div>
        )}
        <div className="flex items-center justify-center gap-2 mb-12">
          {steps.map((s, i) => (
            <div key={s.id} className="flex items-center">
              <div
                className={`flex items-center gap-2 px-4 py-2 rounded-full text-sm transition-all ${
                  i <= currentStepIndex
                    ? "bg-primary/20 text-primary"
                    : "text-text-muted"
                }`}
              >
                <s.icon className="w-4 h-4" />
                <span className="hidden sm:inline">{s.label}</span>
              </div>
              {i < steps.length - 1 && (
                <div
                  className={`w-8 h-0.5 mx-2 ${
                    i < currentStepIndex ? "bg-primary" : "bg-border"
                  }`}
                />
              )}
            </div>
          ))}
        </div>

        {step === "org-detect" && companyNotFound && (
          <div className="max-w-xl mx-auto">
            <div className="glass rounded-xl p-8 text-center">
              <div className="w-14 h-14 rounded-2xl bg-primary/10 flex items-center justify-center mx-auto mb-5">
                <Building2 className="w-7 h-7 text-primary" />
              </div>
              <h1 className="text-2xl font-bold mb-3">Your company isn&apos;t on YesBoss yet</h1>
              <p className="text-text-muted mb-8">
                We couldn&apos;t find a company for <strong className="text-foreground">{user?.email}</strong>.
                Your company&apos;s owner needs to set it up on YesBoss first and add you to the team.
                Once they have, log in with this email and you&apos;ll go straight in.
              </p>
              <div className="flex flex-col gap-3">
                <button
                  onClick={signOut}
                  className="w-full py-3.5 rounded-xl bg-accent hover:bg-accent-hover text-white font-semibold transition-all cursor-pointer"
                >
                  Use a different email
                </button>
                <button
                  onClick={handleImTheOwner}
                  disabled={switchingToOwner}
                  className="w-full py-3.5 rounded-xl border border-border hover:bg-surface-light font-medium transition-colors cursor-pointer disabled:opacity-60"
                >
                  {switchingToOwner ? "Switching your account…" : "I\u2019m the owner, set up my company"}
                </button>
                {ownerSwitchError && <p role="alert" className="text-sm text-red-400">{ownerSwitchError}</p>}
              </div>
            </div>
          </div>
        )}

        {step === "org-detect" && !companyNotFound && (
          <div className="max-w-xl mx-auto">
            <div className="text-center mb-8">
              <h1 className="text-3xl font-bold mb-2">
                Find your <span className="gradient-text">organization</span>
              </h1>
              <p className="text-text-muted">
                We&apos;ll try to auto-detect your organization from your email domain.
              </p>
            </div>

            <div className="glass rounded-xl p-6 mb-6">
              <div className="flex items-center gap-3 mb-4">
                <Sparkles className="w-5 h-5 text-primary" />
                <span className="font-medium text-sm">AI Detection</span>
              </div>

              {empData.orgId ? (
                <div className="flex items-center gap-4">
                  <div className="w-12 h-12 rounded-xl bg-primary/10 flex items-center justify-center">
                    <Building2 className="w-6 h-6 text-primary" />
                  </div>
                  <div>
                    <p className="font-semibold">{empData.orgName}</p>
                    <p className="text-sm text-text-muted">{empData.orgDomain}</p>
                  </div>
                  <CheckCircle className="w-6 h-6 text-emerald-400 ml-auto" />
                </div>
              ) : (
                <div className="flex items-center gap-3 text-sm text-text-muted">
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Checking your email domain...
                </div>
              )}
            </div>

            <div className="flex gap-3">
              <button
                onClick={() => setStep("department")}
                disabled={!empData.orgId}
                className="flex-1 py-4 rounded-xl bg-accent hover:bg-accent-hover text-white font-semibold transition-all cursor-pointer hover:shadow-lg hover:shadow-accent/25 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
              >
                Continue
                <ArrowRight className="w-5 h-5" />
              </button>
            </div>
          </div>
        )}

        {step === "department" && (
          <div className="max-w-xl mx-auto">
            <div className="text-center mb-8">
              <h1 className="text-3xl font-bold mb-2">
                What&apos;s your <span className="gradient-text">department?</span>
              </h1>

            </div>

            <p className="text-center text-sm text-text-muted mb-4">
              Pick every department you work in. The first one you pick is your main one.
            </p>

            <div className="grid grid-cols-2 gap-3 mb-6">
              {aiSuggestions.map((dept, i) => {
                const picked = hasDept(dept);
                const order = empData.departments.findIndex((x) => x.toLowerCase() === dept.toLowerCase()) + 1;
                return (
                  <button
                    key={i}
                    type="button"
                    role="checkbox"
                    aria-checked={picked}
                    onClick={() => toggleDept(dept)}
                    className={`p-4 rounded-xl border-2 transition-all cursor-pointer text-left flex items-center justify-between gap-2 ${
                      picked ? "border-primary bg-primary/10" : "border-border hover:border-border-light"
                    }`}
                  >
                    <span className="font-medium text-sm">{dept}</span>
                    {picked && <span className="text-xs font-bold text-primary">{order === 1 ? "Main" : order}</span>}
                  </button>
                );
              })}
            </div>

            <div className="relative mb-6">
              <div className="absolute inset-0 flex items-center">
                <div className="w-full border-t border-border" />
              </div>
              <div className="relative flex justify-center text-sm">
                <span className="px-4 bg-background text-text-muted">or type your own</span>
              </div>
            </div>

            <div className="flex gap-2 mb-4">
              <input
                type="text"
                value={customDept}
                onChange={(e) => setCustomDept(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addCustomDept();
                  }
                }}
                placeholder="e.g. Product Design, Data Science..."
                aria-label="Type a department and press Add"
                className="flex-1 min-w-0 px-4 py-3.5 rounded-xl bg-surface border border-border focus:border-primary focus:outline-none transition-colors text-sm"
              />
              <button
                type="button"
                onClick={addCustomDept}
                disabled={!customDept.trim() || empData.departments.length >= MAX_DEPARTMENTS}
                className="px-5 rounded-xl bg-surface border border-border hover:border-primary text-sm font-semibold cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Add
              </button>
            </div>

            <div className="mb-6 min-h-[2.5rem]" aria-live="polite">
              {empData.departments.length === 0 ? (
                <p className="text-sm text-text-muted text-center">Nothing picked yet.</p>
              ) : (
                <ul className="flex flex-wrap gap-2">
                  {empData.departments.map((d, i) => (
                    <li key={d} className="inline-flex items-center gap-2 rounded-full border-2 border-primary bg-primary/10 pl-3 pr-1.5 py-1 text-sm font-medium">
                      {d}
                      {i === 0 && empData.departments.length > 1 && <span className="text-[11px] font-bold text-primary">main</span>}
                      <button type="button" onClick={() => toggleDept(d)} aria-label={`Remove ${d}`} className="grid h-5 w-5 place-items-center rounded-full hover:bg-primary/20 cursor-pointer">×</button>
                    </li>
                  ))}
                </ul>
              )}
              {empData.departments.length >= MAX_DEPARTMENTS && <p className="mt-2 text-xs text-text-muted">That is the most you can pick ({MAX_DEPARTMENTS}).</p>}
            </div>

            <div className="flex gap-3">
              <button
                onClick={() => setStep("org-detect")}
                className="flex-1 py-4 rounded-xl glass hover:bg-surface-light text-foreground font-medium transition-all cursor-pointer flex items-center justify-center gap-2"
              >
                <ArrowLeft className="w-5 h-5" />
                Back
              </button>
              <button
                onClick={() => setStep("manager")}
                disabled={empData.departments.length === 0}
                className="flex-1 py-4 rounded-xl bg-accent hover:bg-accent-hover text-white font-semibold transition-all cursor-pointer hover:shadow-lg hover:shadow-accent/25 disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
              >
                Continue
                <ArrowRight className="w-5 h-5" />
              </button>
            </div>
          </div>
        )}

        {step === "manager" && (
          <div className="max-w-xl mx-auto">
            <div className="text-center mb-8">
              <h1 className="text-3xl font-bold mb-2">
                Who do you <span className="gradient-text">report to?</span>
              </h1>
              <p className="text-text-muted">
                This helps us build your organization hierarchy and route tasks correctly.
              </p>
            </div>

            <div className="space-y-5 mb-8">
              <div>
                <label className="block text-sm font-medium mb-2">Manager / Reporting To</label>
                <div className="relative">
                  <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-5 h-5 text-text-muted" />
                  <input
                    type="text"
                    value={managerSearch}
                    onChange={(e) => searchManagers(e.target.value)}
                    onFocus={() => searchManagers(managerSearch)}
                    placeholder="Search for your manager..."
                    className="w-full pl-12 pr-4 py-3.5 rounded-xl bg-surface border border-border focus:border-primary focus:outline-none transition-colors text-sm"
                  />
                </div>
                {managerResults.length > 0 && (
                  <div className="mt-2 border border-border rounded-xl max-h-48 overflow-y-auto">
                    {managerResults
                      .filter((emp) => emp.email?.toLowerCase() !== user?.email?.toLowerCase())   // nobody reports to themselves
                      .map((emp) => (
                      <button
                        key={emp._id}
                        onClick={() => {
                          setEmpData({ ...empData, managerId: emp._id, managerName: emp.full_name });
                          setManagerSearch(emp.full_name);
                          setManagerResults([]);
                        }}
                        className="w-full px-4 py-3 text-left hover:bg-surface-light transition-colors flex items-center gap-3 cursor-pointer"
                      >
                        <div className="w-8 h-8 rounded-full bg-primary/20 flex items-center justify-center">
                          <span className="text-xs text-primary font-medium">
                            {emp.full_name.charAt(0)}
                          </span>
                        </div>
                        <div>
                          <p className="text-sm font-medium">{emp.full_name}</p>
                          <p className="text-xs text-text-muted">{emp.role} - {emp.department}</p>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
                {empData.managerId && (
                  <div className="mt-2 flex items-center gap-2 p-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20">
                    <CheckCircle className="w-4 h-4 text-emerald-400" />
                    <span className="text-sm text-emerald-300">Selected: {empData.managerName}</span>
                    <button
                      onClick={() => setEmpData({ ...empData, managerId: "", managerName: "" })}
                      className="ml-auto cursor-pointer"
                    >
                      <X className="w-4 h-4 text-text-muted hover:text-foreground" />
                    </button>
                  </div>
                )}
              </div>

              <div>
                <label className="block text-sm font-medium mb-2">Your Role / Title</label>
                <div className="relative">
                  <input
                    type="text"
                    value={empData.role}
                    onChange={(e) => {
                      setEmpData({ ...empData, role: e.target.value });
                      fetchRoleSuggestions(e.target.value);
                    }}
                    onFocus={() => fetchRoleSuggestions(empData.role)}
                    onBlur={() => {
                      setTimeout(() => setShowRoleSuggestions(false), 200);
                      if (empData.role && !GENERIC_TITLES.has(empData.role.toLowerCase().trim())) {
                        fetch(`${API_URL}/org-chart/role-register?role=${encodeURIComponent(empData.role)}`, { method: "POST" }).catch(() => {});
                      }
                    }}
                    placeholder="e.g. Senior Developer, Marketing Manager..."
                    className="w-full px-4 py-3.5 rounded-xl bg-surface border border-border focus:border-primary focus:outline-none transition-colors text-sm"
                  />
                  {showRoleSuggestions && roleSuggestions.length > 0 && (
                    <div className="absolute z-10 mt-1 w-full border border-border rounded-xl max-h-48 overflow-y-auto bg-background shadow-lg">
                      {roleSuggestions.map((suggestion, idx) => (
                        <button
                          key={idx}
                          onMouseDown={() => {
                            setEmpData({ ...empData, role: suggestion });
                            setShowRoleSuggestions(false);
                            setRoleSuggestions([]);
                          }}
                          className="w-full px-4 py-3 text-left hover:bg-surface-light transition-colors text-sm cursor-pointer"
                        >
                          {suggestion}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              <div>
                <label className="block text-sm font-medium mb-2">
                  Direct Reports <span className="text-text-muted font-normal">(optional)</span>
                </label>
                <div className="relative">
                  <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-5 h-5 text-text-muted" />
                  <input
                    type="text"
                    value={subordinateSearch}
                    onChange={(e) => searchSubordinates(e.target.value)}
                    placeholder="Search team members who report to you..."
                    className="w-full pl-12 pr-4 py-3.5 rounded-xl bg-surface border border-border focus:border-primary focus:outline-none transition-colors text-sm"
                  />
                </div>
                {subordinateResults.length > 0 && (
                  <div className="mt-2 border border-border rounded-xl max-h-48 overflow-y-auto">
                    {subordinateResults
                      .filter((emp) => emp.email?.toLowerCase() !== user?.email?.toLowerCase())
                      .filter((emp) => !selectedSubordinates.find((s) => s._id === emp._id))
                      .map((emp) => (
                        <button
                          key={emp._id}
                          onClick={() => {
                            setSelectedSubordinates([...selectedSubordinates, emp]);
                            setSubordinateSearch("");
                            setSubordinateResults([]);
                          }}
                          className="w-full px-4 py-3 text-left hover:bg-surface-light transition-colors flex items-center gap-3 cursor-pointer"
                        >
                          <div className="w-8 h-8 rounded-full bg-primary/20 flex items-center justify-center">
                            <span className="text-xs text-primary font-medium">
                              {emp.full_name.charAt(0)}
                            </span>
                          </div>
                          <div>
                            <p className="text-sm font-medium">{emp.full_name}</p>
                            <p className="text-xs text-text-muted">{emp.role} - {emp.department}</p>
                          </div>
                        </button>
                      ))}
                  </div>
                )}
                {selectedSubordinates.length > 0 && (
                  <div className="mt-2 space-y-2">
                    {selectedSubordinates.map((emp) => (
                      <div
                        key={emp._id}
                        className="flex items-center gap-2 p-2 rounded-lg bg-surface border border-border"
                      >
                        <div className="w-8 h-8 rounded-full bg-primary/20 flex items-center justify-center">
                          <span className="text-xs text-primary font-medium">
                            {emp.full_name.charAt(0)}
                          </span>
                        </div>
                        <div className="flex-1">
                          <p className="text-sm font-medium">{emp.full_name}</p>
                          <p className="text-xs text-text-muted">{emp.role}</p>
                        </div>
                        <button
                          onClick={() =>
                            setSelectedSubordinates(selectedSubordinates.filter((s) => s._id !== emp._id))
                          }
                          className="cursor-pointer"
                        >
                          <X className="w-4 h-4 text-text-muted hover:text-foreground" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            <div className="flex gap-3">
              <button
                onClick={() => setStep("department")}
                className="flex-1 py-4 rounded-xl glass hover:bg-surface-light text-foreground font-medium transition-all cursor-pointer flex items-center justify-center gap-2"
              >
                <ArrowLeft className="w-5 h-5" />
                Back
              </button>
              <button
                onClick={() => {
                  // Saving here is what joins this person to the company (and adds them to its org chart). This button used to go
                  // straight to the dashboard without saving, so nobody who joined by email domain was ever attached to the company.
                  const subordinates = selectedSubordinates.map((s) => s._id);
                  setEmpData({ ...empData, subordinates });
                  void goToDashboard(subordinates);
                }}
                disabled={isRedirecting}
                className="flex-1 py-4 rounded-xl bg-accent hover:bg-accent-hover text-white font-semibold transition-all cursor-pointer hover:shadow-lg hover:shadow-accent/25 flex items-center justify-center gap-2"
              >
                Continue
                <ArrowRight className="w-5 h-5" />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
