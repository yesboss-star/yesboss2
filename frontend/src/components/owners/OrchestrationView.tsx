"use client";

import MemberEmailEditor from "@/components/owners/MemberEmailEditor";
import { useEffect, useState, useRef } from "react";
import { useOrgChartStore, OrgMember } from "@/stores/orgChartStore";
import { useTaskStore } from "@/stores/taskStore";
import { useGoalStore } from "@/stores/goalStore";
import { useOrganizationStore } from "@/stores/organizationStore";
import { useAuth } from "@/contexts/AuthContext";
import {
  Share2,
  Upload,
  UserPlus,
  Mail,
  Loader2,
  Plus,
  Minus,
  Trash2,
  Send,
  ArrowRight,
  CheckCircle,
  AlertCircle,
  FileSpreadsheet,
  FileText,
  X,
  UserCheck,
  Building2,
  ChevronDown,
  Check,
} from "lucide-react";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  Badge,
  Button,
  Input,
  Select,
  Modal,
} from "@/components/ui";

function getRoleColor(role: string) {
  switch (role.toLowerCase()) {
    case "ceo":
    case "founder":
    case "owner":
      return "text-purple-400 bg-purple-500/10 border-purple-500/20";
    case "cto":
    case "cfo":
    case "coo":
    case "cxo":
      return "text-primary bg-primary/10 border-primary/20";
    case "vp":
    case "director":
    case "head":
      return "text-amber-400 bg-amber-500/10 border-amber-500/20";
    case "manager":
    case "lead":
      return "text-emerald-400 bg-emerald-500/10 border-emerald-500/20";
    default:
      return "text-gray-400 bg-gray-500/10 border-gray-500/20";
  }
}

function TreeNode({
  node,
  onAdd,
  onDelete,
  onSelect,
  statusMap,
  filter,
}: {
  node: OrgMember;
  onAdd: (parentEmail: string) => void;
  onDelete: (memberId: string) => void;
  onSelect: (member: OrgMember) => void;
  statusMap?: Map<string, { integrated: boolean }>;
  filter?: "all" | "integrated" | "not";
}) {
  const [expanded, setExpanded] = useState(false);
  const hasChildren = node.children && node.children.length > 0;
  const st = statusMap?.get(node.email?.toLowerCase() || "");
  const isIntegrated = st?.integrated === true;
  const isDimmed = filter === "integrated" ? !isIntegrated : filter === "not" ? isIntegrated : false;

  const isRoot =
    node.role?.toLowerCase() === "ceo" ||
    node.role?.toLowerCase() === "founder" ||
    node.role?.toLowerCase() === "owner";

  return (
    <div className="flex items-start">
      <div className="relative group flex-shrink-0">
        <div
          onClick={() => onSelect(node)}
          className={`relative w-52 p-3 rounded-xl border transition-all duration-200 cursor-pointer hover:shadow-lg hover:border-primary/30 ${isDimmed ? "opacity-40 grayscale" : ""} ${
            isRoot
              ? "bg-gradient-to-br from-primary/10 to-purple-500/10 border-primary/30 shadow-md"
              : "bg-surface/80 border-border/50 hover:bg-surface"
          }`}
        >
          {/* Integration dot */}
          <div
            className={`absolute -top-1 -left-1 w-3 h-3 rounded-full border-2 border-background shadow-sm ${isIntegrated ? "bg-emerald-500" : "bg-gray-400"} ${isDimmed ? "opacity-50" : ""}`}
            title={isIntegrated ? "Integrated" : "Not integrated"}
          />
          {/* Role + Department badges */}
          <div className="flex items-center gap-1.5 flex-wrap mb-2.5">
            <span className={`text-[10px] px-2 py-0.5 rounded-full border font-medium ${getRoleColor(node.role)}`}>
              {node.role}
            </span>
            {node.department && (
              <span className="text-[10px] px-2 py-0.5 rounded-full bg-surface border border-border/50 text-text-muted">
                {node.department}
              </span>
            )}
          </div>
          {/* Avatar + Name + Email */}
          <div className="flex items-center gap-3">
            <div
              className={`w-10 h-10 rounded-lg flex items-center justify-center flex-shrink-0 shadow-sm ${
                isRoot
                  ? "bg-gradient-to-br from-primary to-purple-500"
                  : "bg-gradient-to-br from-primary/30 to-purple-500/30"
              }`}
            >
              <span className="text-sm font-bold text-white">{node.full_name?.charAt(0) || "?"}</span>
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold truncate">{node.full_name}</p>
              <p className="text-[10px] text-text-muted truncate">{node.email}</p>
            </div>
          </div>
          {/* Hover actions */}
          <div className="absolute -top-1.5 -right-1.5 flex gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity">
            <button
              onClick={(e) => { e.stopPropagation(); onAdd(node.email); }}
              className="w-5 h-5 rounded-full bg-primary text-white flex items-center justify-center hover:bg-primary/80 transition-all hover:scale-110 cursor-pointer shadow-sm"
              title="Add direct report"
            >
              <Plus className="w-3 h-3" />
            </button>
            <button
              onClick={(e) => { e.stopPropagation(); onDelete(node.id); }}
              className="w-5 h-5 rounded-full bg-rose-500 text-white flex items-center justify-center hover:bg-rose-600 transition-all hover:scale-110 cursor-pointer shadow-sm"
              title="Remove member"
            >
              <X className="w-3 h-3" />
            </button>
          </div>
          {/* Expand/Collapse */}
          {hasChildren && (
            <button
              onClick={(e) => { e.stopPropagation(); setExpanded(!expanded); }}
              className="absolute -right-2 top-1/2 -translate-y-1/2 translate-x-full w-5 h-5 rounded-full bg-surface border border-border flex items-center justify-center hover:bg-primary/10 hover:border-primary/30 transition-all z-10 cursor-pointer shadow-sm"
              title={expanded ? "Collapse" : "Expand"}
            >
              {expanded ? (
                <Minus className="w-3 h-3 text-text-muted" />
              ) : (
                <Plus className="w-3 h-3 text-primary" />
              )}
            </button>
          )}
        </div>
      </div>

      {/* Children */}
      {hasChildren && expanded && (
        <div className="flex items-stretch ml-1">
          <div className="w-4 flex items-center">
            <div className="h-px bg-border/60 w-full" />
          </div>
          <div className="border-l-2 border-border/60 pl-4 flex flex-col gap-2">
            {node.children!.map((child, i) => (
              <div key={child.id || i} className="relative">
                <div className="absolute left-0 top-1/2 -translate-x-full w-4 h-px bg-border/60" />
                <TreeNode node={child} onAdd={onAdd} onDelete={onDelete} onSelect={onSelect} statusMap={statusMap} filter={filter} />
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default function OrchestrationView() {
  const { tree, members, loading, fetchOrgTree, uploadFile, addMember, deleteMember, memberStatus, statusLoading, provider, fetchMemberStatus, sendReminder } =
    useOrgChartStore();
  const { organization } = useOrganizationStore();
  const { user } = useAuth();
  const [statusFilter, setStatusFilter] = useState<"all" | "integrated" | "not">("all");
  const [sendingMail, setSendingMail] = useState(false);
  const [reminderMsg, setReminderMsg] = useState<string | null>(null);

  const getOwnerRank = (): number | null => {
    if (!organization || !user?.uid) return null;
    if (organization.owner_id === user.uid) return 1;
    const idx = (organization.co_owners || []).indexOf(user.uid);
    if (idx >= 0) return idx + 2;
    return organization.ownerRank || null;
  };

  const getOwnerLabel = (rank: number): string => {
    if (rank === 1) return "Primary Owner";
    if (rank === 2) return "2nd Owner";
    if (rank === 3) return "3rd Owner";
    return `${rank}th Owner`;
  };

  const ownerRank = getOwnerRank();
  const { createTask, fetchTasks } = useTaskStore();
  const { createGoal } = useGoalStore();

  const [showUploadModal, setShowUploadModal] = useState(false);
  const [showManualModal, setShowManualModal] = useState(false);
  const [showAssignModal, setShowAssignModal] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [addChildFor, setAddChildFor] = useState<string | null>(null);
  const [existingOrgTask, setExistingOrgTask] = useState<{
    assignee_email: string;
    assignee_name: string;
    status: string;
  } | null>(null);

  const [selectedMember, setSelectedMember] = useState<OrgMember | null>(null);

  const [uploadResult, setUploadResult] = useState<{
    inserted: number;
    errors: string[];
    invites_queued?: number;
  } | null>(null);
  // "Email them an invite to join YesBoss": on by default, the owner can untick it
  const [inviteUploaded, setInviteUploaded] = useState(true);
  const [inviteNewMember, setInviteNewMember] = useState(true);

  const [manualForm, setManualForm] = useState({
    email: "",
    full_name: "",
    role: "employee",
    department: "",
    manager_email: "",
  });

  const [nameSuggestions, setNameSuggestions] = useState<OrgMember[]>([]);
  const [emailSuggestions, setEmailSuggestions] = useState<OrgMember[]>([]);
  const [showNameSuggestions, setShowNameSuggestions] = useState(false);
  const [showEmailSuggestions, setShowEmailSuggestions] = useState(false);

  const [assignForm, setAssignForm] = useState({
    assignee_email: "",
    assignee_name: "",
    message: "",
  });

  const [assigneeQuery, setAssigneeQuery] = useState("");
  const [showAssigneeSuggestions, setShowAssigneeSuggestions] = useState(false);
  const assigneeRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const h = (e: MouseEvent) => { if (assigneeRef.current && !assigneeRef.current.contains(e.target as Node)) setShowAssigneeSuggestions(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);

  const assigneeSelected = members.find((m) => m.email === assignForm.assignee_email);
  const filteredAssignees = members.filter((m) => {
    const q = assigneeQuery.toLowerCase();
    return m.full_name.toLowerCase().includes(q) || m.email.toLowerCase().includes(q);
  });

  const [addMethod, setAddMethod] = useState<"upload" | "manual" | "assign" | null>(null);

  useEffect(() => {
    fetchOrgTree(organization?.id);
  }, [fetchOrgTree, organization?.id]);

  useEffect(() => {
    if (organization?.id) fetchMemberStatus(organization.id);
  }, [organization?.id, fetchMemberStatus]);

  // Derived integration helpers
  const statusMap = new Map<string, { integrated: boolean }>();
  (memberStatus || []).forEach((s: any) => statusMap.set((s.email || "").toLowerCase(), { integrated: !!s.integrated }));
  const integratedCount = (memberStatus || []).filter((s: any) => s.integrated).length;
  const notIntegrated = (memberStatus || []).filter((s: any) => !s.integrated);
  const notIntegratedEmails = notIntegrated.map((s: any) => s.email);
  const handleSendReminder = async (emails?: string[]) => {
    const target = emails && emails.length ? emails : notIntegratedEmails;
    if (!target.length) return;
    setSendingMail(true);
    setReminderMsg(null);
    try {
      const res = await sendReminder(target, organization?.id);
      setReminderMsg(`Reminder sent to ${res.sent} member${res.sent!==1?"s":""}`);
      await fetchMemberStatus(organization?.id);
    } catch (e: any) {
      setReminderMsg(e.message || "Failed to send");
    } finally {
      setSendingMail(false);
      setTimeout(() => setReminderMsg(null), 3000);
    }
  };

  useEffect(() => {
    if (!organization?.id) return;
    fetchTasks(organization.id).then(() => {
      const { tasks } = useTaskStore.getState();
      const orgTask = tasks.find(
        (t) =>
          t.title.includes("Build organization chart") &&
          t.assignee_id &&
          t.status !== "completed" &&
          t.status !== "cancelled"
      );
      if (orgTask) {
        const assigneeIds = orgTask.assignee_id || [];
        const firstAssignee = assigneeIds[0] || "";
        const matched = members.find((m) => assigneeIds.includes(m.email));
        setExistingOrgTask({
          assignee_email: firstAssignee,
          assignee_name: matched?.full_name || firstAssignee,
          status: orgTask.status,
        });
      } else {
        setExistingOrgTask(null);
      }
    });
  }, [organization?.id, fetchTasks, members]);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files && e.target.files[0]) {
      setSelectedFile(e.target.files[0]);
    }
  };

  const handleUpload = async () => {
    if (!selectedFile) return;
    setUploading(true);
    try {
      const result = await uploadFile(selectedFile, organization?.id, inviteUploaded);
      setUploadResult(result);
      fetchMemberStatus(organization?.id);
    } catch (err: any) {
      setUploadResult({ inserted: 0, errors: [err.message] });
    } finally {
      setUploading(false);
    }
  };

  const handleNameChange = (value: string) => {
    setManualForm({ ...manualForm, full_name: value });
    if (value.trim()) {
      const matches = members.filter(m =>
        m.full_name.toLowerCase().includes(value.toLowerCase())
      );
      setNameSuggestions(matches);
      setShowNameSuggestions(matches.length > 0);
    } else {
      setShowNameSuggestions(false);
    }
  };

  const handleEmailChange = (value: string) => {
    setManualForm({ ...manualForm, email: value });
    if (value.trim()) {
      const matches = members.filter(m =>
        m.email.toLowerCase().includes(value.toLowerCase())
      );
      setEmailSuggestions(matches);
      setShowEmailSuggestions(matches.length > 0);
    } else {
      setShowEmailSuggestions(false);
    }
  };

  const handleAddChild = (parentEmail: string) => {
    setManualForm({ ...manualForm, manager_email: parentEmail });
    setAddChildFor(parentEmail);
    setShowManualModal(true);
  };

  const handleManualAdd = async () => {
    if (!manualForm.email || !manualForm.full_name) return;
    try {
      await addMember({ ...manualForm, send_invite: inviteNewMember }, organization?.id);
      fetchMemberStatus(organization?.id);
      setShowManualModal(false);
      setAddChildFor(null);
      setManualForm({
        email: "",
        full_name: "",
        role: "employee",
        department: "",
        manager_email: "",
      });
    } catch {}
  };

  const handleAssign = async () => {
    if (!assignForm.assignee_email || !organization?.id) return;
    try {
      // Create a goal first
      const goal = await createGoal({
        title: `Build organization chart for ${organization.name}`,
        description:
          assignForm.message ||
          "Set up the organization chart with team members, roles, and reporting structure.",
        priority: "high",
        assignee_id: assignForm.assignee_email ? [assignForm.assignee_email] : undefined,
        assignee_name: [members.find((m) => m.email === assignForm.assignee_email)?.full_name || assignForm.assignee_email || ""],
        reviewer_name: user?.email ? [user.email] : [],
        organization_id: organization.id,
      });

      // Create a task linked to the goal
      const task = await createTask({
        title: `Build organization chart for ${organization.name}`,
        description:
          assignForm.message ||
          "Please set up the organization chart with team members, roles, and reporting structure.",
        priority: "high",
        goal_id: goal.id,
        assignee_id: assignForm.assignee_email ? [assignForm.assignee_email] : undefined,
        organization_id: organization.id,
      });

      setExistingOrgTask({
        assignee_email: assignForm.assignee_email,
        assignee_name:
          members.find((m) => m.email === assignForm.assignee_email)?.full_name ||
          assignForm.assignee_email,
        status: task.status || "pending",
      });

      setShowAssignModal(false);
      setAssignForm({ assignee_email: "", assignee_name: "", message: "" });
    } catch (e) {
      console.error("Failed to assign org chart task:", e);
    }
  };

  // removing someone asks first, in a dialog on the page
  const [memberToRemove, setMemberToRemove] = useState<{ id: string; name: string } | null>(null);
  const handleDeleteMember = (memberId: string) => {
    const hit = members.find((m) => m.id === memberId);
    setMemberToRemove({ id: memberId, name: hit?.full_name || hit?.email || "this member" });
  };
  const confirmRemoveMember = async () => {
    if (!memberToRemove) return;
    const { id } = memberToRemove;
    setMemberToRemove(null);
    await deleteMember(id, organization?.id);
    fetchMemberStatus(organization?.id);
  };

  const getInitialView = () => {
    if (members.length === 0) return "empty";
    return "chart";
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl md:text-3xl font-bold bg-gradient-to-r from-foreground to-primary bg-clip-text text-transparent">
            Organization Orchestration
          </h1>
          <p className="text-text-muted mt-1">
            Build and visualize your organizational structure
            {ownerRank && (
              <span className="ml-2 text-[10px] px-2 py-0.5 rounded-full bg-purple-500/10 text-purple-400 border border-purple-500/20 font-medium">
                {getOwnerLabel(ownerRank)}
              </span>
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline" className="text-xs">
            {members.length} members
          </Badge>
          {members.length > 0 && (
            <>
              <span className="text-xs text-text-muted hidden sm:inline">·</span>
              <Badge variant="outline" className="text-xs border-emerald-500/20 text-emerald-400 bg-emerald-500/10">
                {statusLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : `${integratedCount} integrated`}
              </Badge>
              <Badge variant="outline" className="text-xs border-amber-500/20 text-amber-400 bg-amber-500/10">
                {statusLoading ? <Loader2 className="w-3 h-3 animate-spin" /> : `${memberStatus.length - integratedCount} not`}
              </Badge>
              {provider && <Badge variant="outline" className="text-xs capitalize">{provider}</Badge>}
            </>
          )}
        </div>
      </div>
      {members.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex p-1 rounded-xl bg-surface border border-border">
            {(["all", "integrated", "not"] as const).map((f) => (
              <button
                key={f}
                onClick={() => setStatusFilter(f)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors cursor-pointer ${statusFilter === f ? "bg-primary text-white shadow-sm" : "text-text-muted hover:text-foreground"}`}
              >
                {f === "all" ? "All" : f === "integrated" ? "Integrated" : "Not integrated"}
              </button>
            ))}
          </div>
          <Button
            onClick={() => handleSendReminder()}
            disabled={sendingMail || notIntegratedEmails.length === 0 || statusLoading}
            variant="outline"
            size="sm"
            className="cursor-pointer"
          >
            {sendingMail ? <Loader2 className="w-4 h-4 animate-spin mr-1" /> : <Mail className="w-4 h-4 mr-1" />}
            Send mail to not integrated ({notIntegratedEmails.length})
          </Button>
          {reminderMsg && <span className="text-xs text-emerald-400">{reminderMsg}</span>}
        </div>
      )}

      {members.length === 0 ? (
        <Card className="border-primary/20 bg-gradient-to-br from-primary/5 to-purple-500/5">
          <CardContent className="p-8">
            <div className="flex flex-col items-center text-center max-w-lg mx-auto">
              <div className="w-16 h-16 rounded-2xl bg-gradient-to-br from-primary/20 to-purple-500/20 flex items-center justify-center mb-4">
                <Share2 className="w-8 h-8 text-primary" />
              </div>
              <h2 className="text-xl font-semibold mb-2">
                Build Your Organization Chart
              </h2>
              <p className="text-sm text-text-muted mb-6">
                Choose how you'd like to set up your org structure. You can upload a file,
                add members manually, or assign this task to a team member.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 w-full">
                <button
                  onClick={() => {
                    setAddMethod("upload");
                    setShowUploadModal(true);
                  }}
                  className="flex flex-col items-center gap-3 p-6 rounded-2xl bg-surface border border-border/50 hover:border-primary/30 hover:bg-surface-light transition-all group cursor-pointer"
                >
                  <div className="w-12 h-12 rounded-xl bg-primary/10 flex items-center justify-center group-hover:scale-110 transition-transform">
                    <Upload className="w-6 h-6 text-primary" />
                  </div>
                  <div>
                    <p className="text-sm font-medium">Upload File</p>
                    <p className="text-[10px] text-text-muted mt-0.5">
                      CSV or Excel format
                    </p>
                  </div>
                </button>
                <button
                  onClick={() => {
                    setAddMethod("manual");
                    setShowManualModal(true);
                  }}
                  className="flex flex-col items-center gap-3 p-6 rounded-2xl bg-surface border border-border/50 hover:border-primary/30 hover:bg-surface-light transition-all group cursor-pointer"
                >
                  <div className="w-12 h-12 rounded-xl bg-purple-500/10 flex items-center justify-center group-hover:scale-110 transition-transform">
                    <UserPlus className="w-6 h-6 text-purple-400" />
                  </div>
                  <div>
                    <p className="text-sm font-medium">Add Manually</p>
                    <p className="text-[10px] text-text-muted mt-0.5">
                      Enter email & role
                    </p>
                  </div>
                </button>
                <button
                  onClick={() => {
                    setAddMethod("assign");
                    setShowAssignModal(true);
                  }}
                  className="flex flex-col items-center gap-3 p-6 rounded-2xl bg-surface border border-border/50 hover:border-primary/30 hover:bg-surface-light transition-all group cursor-pointer"
                >
                  <div className="w-12 h-12 rounded-xl bg-amber-500/10 flex items-center justify-center group-hover:scale-110 transition-transform">
                    <Send className="w-6 h-6 text-amber-400" />
                  </div>
                  <div>
                    <p className="text-sm font-medium">Assign Task</p>
                    <p className="text-[10px] text-text-muted mt-0.5">
                      Delegate to someone
                    </p>
                  </div>
                </button>
              </div>
            </div>
          </CardContent>
        </Card>
      ) : (
        <div className="flex items-center gap-3 mb-2">
          <Button
            onClick={() => setShowManualModal(true)}
            size="sm"
            className="cursor-pointer"
          >
            <UserPlus className="w-4 h-4 mr-1" /> Add Member
          </Button>
          <Button
            onClick={() => setShowUploadModal(true)}
            variant="outline"
            size="sm"
            className="cursor-pointer"
          >
            <Upload className="w-4 h-4 mr-1" /> Upload CSV/Excel
          </Button>
          <Button
            onClick={() => setShowAssignModal(true)}
            variant="outline"
            size="sm"
            className="cursor-pointer relative"
          >
            <Send className="w-4 h-4 mr-1" /> Assign Task
            {existingOrgTask && (
              <span className="ml-1.5 w-2 h-2 rounded-full bg-primary animate-pulse" title={`Assigned to ${existingOrgTask.assignee_name}`} />
            )}
          </Button>
        </div>
      )}

      {loading && members.length === 0 && (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="w-8 h-8 animate-spin text-primary" />
        </div>
      )}

      {tree.length > 0 && (
        <Card>
          <CardHeader>
            <div className="flex items-center gap-2">
              <Share2 className="w-5 h-5 text-primary" />
              <CardTitle>Organization Structure</CardTitle>
              <Badge variant="default" className="text-[10px] ml-2">
                {tree.length} {tree.length === 1 ? "root" : "roots"}
              </Badge>
            </div>
            <CardDescription>
              Hierarchical view of your team — who reports to whom
            </CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto pb-4">
              <div className="flex flex-col gap-6 min-w-max">
                {tree.map((rootNode, i) => (
                  <TreeNode
                    key={rootNode.id || i}
                    node={rootNode}
                    onAdd={handleAddChild}
                    onDelete={handleDeleteMember}
                    onSelect={setSelectedMember}
                    statusMap={statusMap}
                    filter={statusFilter}
                  />
                ))}
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      <Modal open={showUploadModal} onOpenChange={setShowUploadModal} title="Upload Org Data">
        <div className="p-6 space-y-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-primary/10 flex items-center justify-center">
              <Upload className="w-5 h-5 text-primary" />
            </div>
            <div>
              <h3 className="text-lg font-semibold">Upload Org Data</h3>
              <p className="text-sm text-text-muted">
                Upload CSV or Excel file with these column names:
              </p>
              <div className="flex flex-wrap gap-1.5 mt-1.5">
                {["EmployeeID", "First Name", "Last Name", "Email ID", "Department", "Title", "Reporting To"].map((col) => (
                  <span key={col} className="text-[10px] px-1.5 py-0.5 rounded bg-primary/10 text-primary border border-primary/20">
                    {col}
                  </span>
                ))}
              </div>
            </div>
          </div>

          <div className="border-2 border-dashed border-border/50 rounded-xl p-6 text-center hover:border-primary/30 transition-colors">
            {!selectedFile ? (
              <div>
                <FileSpreadsheet className="w-8 h-8 text-text-muted mx-auto mb-2" />
                <p className="text-sm text-text-muted mb-2">
                  Drop your file here or click to browse
                </p>
                <input
                  type="file"
                  accept=".csv,.xlsx,.xls"
                  onChange={handleFileChange}
                  className="text-sm text-text-muted file:mr-3 file:py-1.5 file:px-4 file:rounded-lg file:border-0 file:text-sm file:font-medium file:bg-primary/10 file:text-primary hover:file:bg-primary/20 cursor-pointer"
                />
              </div>
            ) : (
              <div className="flex items-center justify-center gap-3">
                <FileText className="w-6 h-6 text-primary" />
                <span className="text-sm font-medium">{selectedFile.name}</span>
                <button
                  onClick={() => setSelectedFile(null)}
                  className="p-1 rounded hover:bg-surface cursor-pointer"
                >
                  <X className="w-4 h-4 text-text-muted" />
                </button>
              </div>
            )}
          </div>

          {uploadResult && (
            <div
              className={`p-3 rounded-xl ${
                uploadResult.errors.length > 0
                  ? "bg-amber-500/10 border border-amber-500/20"
                  : "bg-emerald-500/10 border border-emerald-500/20"
              }`}
            >
              <div className="flex items-center gap-2">
                {uploadResult.errors.length > 0 ? (
                  <AlertCircle className="w-4 h-4 text-amber-400" />
                ) : (
                  <CheckCircle className="w-4 h-4 text-emerald-400" />
                )}
                <span className="text-sm">
                  {uploadResult.inserted} members added
                  {!!uploadResult.invites_queued && `, ${uploadResult.invites_queued} invite email${uploadResult.invites_queued === 1 ? "" : "s"} on the way`}
                  {uploadResult.errors.length > 0 &&
                    `, ${uploadResult.errors.length} errors`}
                </span>
              </div>
              {uploadResult.errors.length > 0 && (
                <ul className="mt-2 text-xs text-text-muted space-y-1">
                  {uploadResult.errors.slice(0, 3).map((err, i) => (
                    <li key={i}>{err}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          <label className="flex items-start gap-2 text-sm cursor-pointer">
            <input
              type="checkbox"
              checked={inviteUploaded}
              onChange={(e) => setInviteUploaded(e.target.checked)}
              className="mt-0.5 h-4 w-4 cursor-pointer accent-primary"
            />
            <span>
              Email everyone an invite to join YesBoss
              <span className="block text-xs text-text-muted">People who already have an account are skipped.</span>
            </span>
          </label>

          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setShowUploadModal(false)} className="cursor-pointer">
              Cancel
            </Button>
            <Button
              onClick={handleUpload}
              disabled={!selectedFile || uploading}
              className="cursor-pointer"
            >
              {uploading ? (
                <Loader2 className="w-4 h-4 animate-spin mr-1" />
              ) : (
                <Upload className="w-4 h-4 mr-1" />
              )}
              {uploading ? "Uploading..." : "Upload"}
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={showManualModal} onOpenChange={(open) => { setShowManualModal(open); if (!open) setAddChildFor(null); }} title="Add Member Manually">
        <div className="p-6 space-y-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-purple-500/10 flex items-center justify-center">
              <UserPlus className="w-5 h-5 text-purple-400" />
            </div>
            <div>
              <h3 className="text-lg font-semibold">
                {addChildFor ? "Add Direct Report" : "Add Member Manually"}
              </h3>
              <p className="text-sm text-text-muted">
                {addChildFor
                  ? `Reporting to: ${addChildFor}`
                  : "Enter the details of the team member"}
              </p>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="col-span-2 relative">
              <label className="text-xs text-text-muted mb-1 block">Full Name</label>
              <Input
                value={manualForm.full_name}
                onChange={(e) => handleNameChange(e.target.value)}
                onFocus={() => {
                  if (nameSuggestions.length > 0) setShowNameSuggestions(true);
                }}
                onBlur={() => setTimeout(() => setShowNameSuggestions(false), 200)}
                placeholder="John Doe"
              />
              {showNameSuggestions && (
                <div className="absolute z-10 top-full mt-1 left-0 right-0 bg-surface border border-border rounded-xl shadow-lg max-h-40 overflow-y-auto">
                  {nameSuggestions.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onMouseDown={() => {
                        setManualForm({ ...manualForm, full_name: m.full_name, email: m.email });
                        setShowNameSuggestions(false);
                      }}
                      className="w-full text-left px-3 py-2 text-sm hover:bg-primary/10 transition-colors cursor-pointer"
                    >
                      <span className="font-medium">{m.full_name}</span>
                      <span className="text-text-muted text-xs ml-2">{m.email}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="col-span-2 relative">
              <label className="text-xs text-text-muted mb-1 block">Email</label>
              <Input
                type="email"
                value={manualForm.email}
                onChange={(e) => handleEmailChange(e.target.value)}
                onFocus={() => {
                  if (emailSuggestions.length > 0) setShowEmailSuggestions(true);
                }}
                onBlur={() => setTimeout(() => setShowEmailSuggestions(false), 200)}
                placeholder="john@company.com"
                icon={<Mail className="w-4 h-4 text-text-muted" />}
              />
              {showEmailSuggestions && (
                <div className="absolute z-10 top-full mt-1 left-0 right-0 bg-surface border border-border rounded-xl shadow-lg max-h-40 overflow-y-auto">
                  {emailSuggestions.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      onMouseDown={() => {
                        setManualForm({ ...manualForm, email: m.email, full_name: m.full_name });
                        setShowEmailSuggestions(false);
                      }}
                      className="w-full text-left px-3 py-2 text-sm hover:bg-primary/10 transition-colors cursor-pointer"
                    >
                      <span className="font-medium">{m.email}</span>
                      <span className="text-text-muted text-xs ml-2">{m.full_name}</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div>
              <label className="text-xs text-text-muted mb-1 block">Role</label>
              <Select
                value={manualForm.role}
                onValueChange={(v) => setManualForm({ ...manualForm, role: v })}
                options={[
                  { value: "ceo", label: "CEO" },
                  { value: "cto", label: "CTO" },
                  { value: "cfo", label: "CFO" },
                  { value: "coo", label: "COO" },
                  { value: "vp", label: "VP" },
                  { value: "director", label: "Director" },
                  { value: "manager", label: "Manager" },
                  { value: "lead", label: "Team Lead" },
                  { value: "employee", label: "Employee" },
                ]}
              />
            </div>
            <div>
              <label className="text-xs text-text-muted mb-1 block">Department</label>
              <Select
                value={manualForm.department}
                onValueChange={(v) => setManualForm({ ...manualForm, department: v })}
                options={[
                  { value: "Engineering", label: "Engineering" },
                  { value: "Marketing", label: "Marketing" },
                  { value: "Sales", label: "Sales" },
                  { value: "Operations", label: "Operations" },
                  { value: "Finance", label: "Finance" },
                  { value: "Human Resources", label: "Human Resources" },
                  { value: "Product", label: "Product" },
                  { value: "Design", label: "Design" },
                  { value: "Customer Support", label: "Customer Support" },
                  { value: "R&D", label: "R&D" },
                  { value: "Supply Chain", label: "Supply Chain" },
                ]}
              />
            </div>
            <div className="col-span-2">
              <label className="text-xs text-text-muted mb-1 block">
                Manager Email
                {addChildFor && <span className="text-primary ml-1">(pre-filled)</span>}
              </label>
              <Input
                type="email"
                value={manualForm.manager_email}
                onChange={(e) =>
                  setManualForm({ ...manualForm, manager_email: e.target.value })
                }
                placeholder="manager@company.com"
                className={addChildFor ? "border-primary/30" : ""}
              />
            </div>
          </div>

          <label className="flex items-start gap-2 text-sm cursor-pointer">
            <input
              type="checkbox"
              checked={inviteNewMember}
              onChange={(e) => setInviteNewMember(e.target.checked)}
              className="mt-0.5 h-4 w-4 cursor-pointer accent-primary"
            />
            <span>
              Email them an invite to join YesBoss
              <span className="block text-xs text-text-muted">Skipped if they already have an account.</span>
            </span>
          </label>

          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={() => setShowManualModal(false)} className="cursor-pointer">
              Cancel
            </Button>
            <Button
              onClick={handleManualAdd}
              disabled={!manualForm.email || !manualForm.full_name}
              className="cursor-pointer"
            >
              <UserCheck className="w-4 h-4 mr-1" /> Add Member
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={!!memberToRemove} onOpenChange={(open) => { if (!open) setMemberToRemove(null); }} title="Remove from the org chart">
        <div className="p-6 space-y-4">
          <p className="text-sm">
            Remove <strong>{memberToRemove?.name}</strong> from the org chart? Their tasks and goals stay where they are.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setMemberToRemove(null)} className="cursor-pointer">Keep</Button>
            <Button onClick={() => void confirmRemoveMember()} className="cursor-pointer bg-rose-500 hover:bg-rose-600">Remove</Button>
          </div>
        </div>
      </Modal>

      <Modal open={showAssignModal} onOpenChange={setShowAssignModal} title="Assign Org Chart Task">
        <div className="p-6 space-y-4">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-amber-500/10 flex items-center justify-center">
              <Send className="w-5 h-5 text-amber-400" />
            </div>
            <div>
              <h3 className="text-lg font-semibold">Assign Org Chart Task</h3>
              <p className="text-sm text-text-muted">
                Delegate the org chart setup to a team member
              </p>
            </div>
          </div>

          {existingOrgTask && (
            <div className="p-3 rounded-xl bg-primary/5 border border-primary/20 flex items-start gap-2">
              <CheckCircle className="w-4 h-4 text-primary mt-0.5 flex-shrink-0" />
              <div>
                <p className="text-sm font-medium">
                  Already assigned to <span className="text-primary">{existingOrgTask.assignee_name}</span>
                </p>
                <div className="text-xs text-text-muted mt-0.5">
                  Status: <Badge variant="outline" className="text-[10px] ml-1">{existingOrgTask.status}</Badge>
                </div>
                <div className="text-xs text-text-muted mt-1">
                  Reassign below to change the assignee, or wait for completion.
                </div>
              </div>
            </div>
          )}

          <div ref={assigneeRef} className="relative">
            <label className="text-xs text-text-muted mb-1 block">
              Assignee
            </label>
            <div className="relative">
              <input
                type="text"
                value={assigneeQuery}
                onChange={(e) => { setAssigneeQuery(e.target.value); setShowAssigneeSuggestions(true); }}
                onFocus={() => setShowAssigneeSuggestions(true)}
                placeholder="Search name or email..."
                className="w-full px-3 py-2 rounded-lg bg-background border border-border text-sm focus:border-primary focus:outline-none pr-8"
              />
              <ChevronDown className="absolute right-2.5 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-text-muted pointer-events-none" />
            </div>
            {showAssigneeSuggestions && (
              <div className="absolute z-50 mt-1 left-0 right-0 bg-background border border-border rounded-xl shadow-2xl max-h-48 overflow-y-auto">
                {filteredAssignees.slice(0, 10).map((m) => (
                  <button key={m.email} type="button"
                    onClick={() => { setAssignForm({ ...assignForm, assignee_email: m.email, assignee_name: m.full_name }); setShowAssigneeSuggestions(false); setAssigneeQuery(""); }}
                    className={`w-full text-left px-3 py-2 text-sm hover:bg-surface flex items-center gap-2 ${assignForm.assignee_email === m.email ? "bg-primary/10" : ""}`}>
                    <div className={`w-3.5 h-3.5 rounded border-2 flex items-center justify-center flex-shrink-0 ${assignForm.assignee_email === m.email ? "bg-primary border-primary" : "border-border"}`}>
                      {assignForm.assignee_email === m.email && <Check className="w-2.5 h-2.5 text-white" />}
                    </div>
                    <span className="w-6 h-6 rounded-full bg-primary/10 flex items-center justify-center text-[9px] font-medium text-primary flex-shrink-0">{m.full_name.charAt(0)}</span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-xs font-medium">{m.full_name}</p>
                      <p className="text-[10px] text-text-muted truncate">{m.email} &middot; {m.department || m.role}</p>
                    </div>
                  </button>
                ))}
                {filteredAssignees.length === 0 && assigneeQuery.trim() && (
                  <div className="p-3 text-xs text-text-muted">No team members found</div>
                )}
              </div>
            )}
          </div>
          <div>
            <label className="text-xs text-text-muted mb-1 block">
              Additional Instructions (optional)
            </label>
            <textarea
              value={assignForm.message}
              onChange={(e) =>
                setAssignForm({ ...assignForm, message: e.target.value })
              }
              placeholder="Please include all team members..."
              className="w-full p-3 rounded-xl bg-surface border border-border text-sm focus:outline-none focus:border-primary transition-colors resize-none h-20"
            />
          </div>

          <div className="p-3 rounded-xl bg-primary/5 border border-primary/10">
            <p className="text-xs text-text-muted">
              You (the owner) will be set as the reviewer. The assignee will see this
              task on their dashboard and can start building the org chart.
            </p>
          </div>

          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setShowAssignModal(false)} className="cursor-pointer">
              Cancel
            </Button>
            <Button
              onClick={handleAssign}
              disabled={!assignForm.assignee_email}
              className="cursor-pointer"
            >
              <ArrowRight className="w-4 h-4 mr-1" /> Assign Task
            </Button>
          </div>
        </div>
      </Modal>

      {selectedMember && (
        <>
          <div
            className="fixed inset-0 z-40 bg-black/50 backdrop-blur-sm"
            onClick={() => setSelectedMember(null)}
          />
          <div className="fixed right-0 top-0 h-full w-96 z-50 bg-background border-l border-border shadow-2xl animate-slide-in-from-right overflow-y-auto">
            <div className="p-6 space-y-5">
              <div className="flex items-start justify-between">
                <div className="flex items-center gap-4">
                  <div className="w-16 h-16 rounded-xl bg-gradient-to-br from-primary/30 to-purple-500/30 flex items-center justify-center shadow-sm">
                    <span className="text-2xl font-bold text-white">{selectedMember.full_name?.charAt(0) || "?"}</span>
                  </div>
                  <div>
                    <h3 className="text-lg font-bold">{selectedMember.full_name}</h3>
                    <span className={`text-[10px] px-2 py-0.5 rounded-full border font-medium ${getRoleColor(selectedMember.role)}`}>
                      {selectedMember.role}
                    </span>
                  </div>
                </div>
                <button
                  onClick={() => setSelectedMember(null)}
                  className="p-1.5 rounded-lg hover:bg-surface text-text-muted hover:text-foreground transition-colors cursor-pointer"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>

              <div className="space-y-2">
                {(() => {
                  const st = statusMap.get((selectedMember.email || "").toLowerCase());
                  const isInt = !!st?.integrated;
                  return (
                    <div className={`flex items-center gap-3 p-3 rounded-xl border ${isInt ? "bg-emerald-500/10 border-emerald-500/20" : "bg-amber-500/10 border-amber-500/20"}`}>
                      <div className={`w-2.5 h-2.5 rounded-full ${isInt ? "bg-emerald-500" : "bg-amber-500"} flex-shrink-0`} />
                      <div className="flex-1 min-w-0">
                        <p className="text-[10px] text-text-muted">{isInt ? "Integrated" : "Not integrated"}{provider ? ` · ${provider}` : ""}</p>
                        <p className="text-sm font-medium">{isInt ? "Connected to YesBoss" : "Needs to connect"}</p>
                      </div>
                      {!isInt && (
                        <Button size="sm" onClick={() => handleSendReminder([selectedMember.email])} disabled={sendingMail} className="cursor-pointer">
                          {sendingMail ? <Loader2 className="w-3 h-3 animate-spin" /> : <Mail className="w-3 h-3 mr-1" />}Remind
                        </Button>
                      )}
                    </div>
                  );
                })()}
                {selectedMember.email && (
                  <div className="flex items-center gap-3 p-3 rounded-xl bg-surface border border-border/50">
                    <Mail className="w-4 h-4 text-text-muted flex-shrink-0" />
                    <div className="min-w-0">
                      <p className="text-[10px] text-text-muted">Email</p>
                      <a href={`mailto:${selectedMember.email}`} className="text-sm text-primary hover:underline font-medium break-all">
                        {selectedMember.email}
                      </a>
                    </div>
                  </div>
                )}
                <MemberEmailEditor
                  key={selectedMember.id}
                  member={selectedMember}
                  orgId={organization?.id}
                  onChanged={(email) => setSelectedMember({ ...selectedMember, email })}
                />
                {selectedMember.department && (
                  <div className="flex items-center gap-3 p-3 rounded-xl bg-surface border border-border/50">
                    <Building2 className="w-4 h-4 text-text-muted flex-shrink-0" />
                    <div>
                      <p className="text-[10px] text-text-muted">Department</p>
                      <p className="text-sm font-medium">{selectedMember.department}</p>
                    </div>
                  </div>
                )}
                {selectedMember.title && (
                  <div className="flex items-center gap-3 p-3 rounded-xl bg-surface border border-border/50">
                    <UserCheck className="w-4 h-4 text-text-muted flex-shrink-0" />
                    <div>
                      <p className="text-[10px] text-text-muted">Title</p>
                      <p className="text-sm font-medium">{selectedMember.title}</p>
                    </div>
                  </div>
                )}
                {selectedMember.manager_email && (
                  <div className="flex items-center gap-3 p-3 rounded-xl bg-surface border border-border/50">
                    <ArrowRight className="w-4 h-4 text-text-muted flex-shrink-0" />
                    <div>
                      <p className="text-[10px] text-text-muted">Reports To</p>
                      <p className="text-sm font-medium">{selectedMember.manager_email}</p>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
