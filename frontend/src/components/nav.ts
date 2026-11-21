import {
  Building2,
  ClipboardList,
  Database,
  FileStack,
  FolderOpen,
  GitCompareArrows,
  Landmark,
  LayoutDashboard,
  LineChart,
  ListChecks,
  Package,
  Scale,
  ScanSearch,
  Settings,
  ShieldCheck,
  Upload,
  Workflow,
} from "lucide-react";

// The sidebar, and the pages the search palette can jump to.
export const navGroups = [
  {
    label: "Engagement",
    items: [
      { to: "/app", icon: LayoutDashboard, label: "Overview" },
      { to: "/app/planning", icon: ClipboardList, label: "Planning" },
      { to: "/app/import", icon: Upload, label: "Import data" },
      { to: "/app/dataset", icon: Database, label: "Dataset readiness" },
    ],
  },
  {
    label: "Audit workspaces",
    items: [
      { to: "/app/scrutiny", icon: ScanSearch, label: "Pre-audit scrutiny" },
      { to: "/app/analytics", icon: LineChart, label: "Analytics" },
      { to: "/app/evidence", icon: FolderOpen, label: "Evidence room" },
      { to: "/app/reconciliations", icon: GitCompareArrows, label: "Reconciliations" },
      { to: "/app/tds", icon: Landmark, label: "TDS reconciliation" },
      { to: "/app/financials", icon: Scale, label: "Financial statements" },
      { to: "/app/workpapers", icon: FileStack, label: "Workpapers" },
      { to: "/app/review", icon: ShieldCheck, label: "Review & controls" },
      { to: "/app/controls", icon: ListChecks, label: "Internal controls" },
      { to: "/app/audit-pack", icon: Package, label: "Final audit pack" },
    ],
  },
  {
    label: "Organisation",
    items: [
      { to: "/setup", icon: Building2, label: "Org & entities" },
      { to: "/flow", icon: Workflow, label: "Product flow map" },
      { to: "/app/settings", icon: Settings, label: "Settings" },
    ],
  },
];
