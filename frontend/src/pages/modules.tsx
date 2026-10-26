import { Link } from "wouter";
import { Shell } from "../components/shell";
import { PageHeader, Pill } from "../components/ui/bits";
import { useRole } from "../components/role";
import { tdsExpenses, evaluateTds, tdsMonths, challans, payroll, evalPayroll } from "../lib/mock-tax";
import { purchaseRecon, purchaseLines, returnStatus, suppliers, boes, evalBoe } from "../lib/mock-gst";
import { tbHeads } from "../lib/mock-docs";
import { ArrowRight, BadgeIndianRupee, Building, FileSearch, FileText, Landmark, Lock, ReceiptText, Ship, ShieldCheck, Users, Wallet, type LucideIcon } from "lucide-react";

type Mod = { code: string; title: string; desc: string; to: string; icon: LucideIcon; flags: number; total: number; status: "Run" | "Not run" | "Restricted"; group: "Direct tax" | "GST" | "Payroll & customs" | "Governance" };

export default function ModulesPage() {
  const { can } = useRole();

  const tds = tdsExpenses.map(evaluateTds);
  const mods: Mod[] = [
    { code: "M3", title: "TDS deducted or not", desc: "Expense ledger vs TDS ledger · section, threshold, shortfall, 40(a)(ia)", to: "/app/modules/tds", icon: BadgeIndianRupee, flags: tds.filter((r) => !r.flag.startsWith("OK")).length, total: tds.length, status: "Run", group: "Direct tax" },
    { code: "M10", title: "TDS challan vs booked", desc: "Challans vs TDS payable vs 26Q/24Q · late deposit interest 201(1A)", to: "/app/modules/tds-challans", icon: Landmark, flags: tdsMonths.filter((m) => m.lateDays > 0 || m.books !== m.challan || m.challan !== m.ret).length + challans.filter((c) => !c.mapped).length, total: tdsMonths.length, status: "Run", group: "Direct tax" },
    { code: "M6", title: "Income tax details", desc: "PAN, AY, filing status, 26AS / AIS / TIS summary, demands", to: "/app/modules/income-tax", icon: FileText, flags: 2, total: 1, status: can("view_income_tax") ? "Run" : "Restricted", group: "Direct tax" },
    { code: "M7", title: "Income tax data fetch", desc: "26AS, AIS, Form 3CD · reconcile TDS receivable and turnover with books", to: "/app/modules/income-tax-fetch", icon: FileSearch, flags: 4, total: 13, status: can("view_income_tax") ? "Run" : "Restricted", group: "Direct tax" },
    { code: "M4", title: "GST details", desc: "GSTIN lookup · GSTR-1/3B filing status · 2B summary · supplier registration", to: "/app/modules/gst-details", icon: Building, flags: returnStatus.filter((r) => r.lateFee > 0).length + suppliers.filter((s) => s.risk !== "OK").length, total: suppliers.length, status: "Run", group: "GST" },
    { code: "M5", title: "GST reconciliation", desc: "Purchase register vs GSTR-2B · GSTR-3B vs books · GSTR-1 vs sales", to: "/app/modules/gst-recon", icon: ReceiptText, flags: purchaseRecon.filter((p) => p.cat !== "Matched").length, total: purchaseRecon.length, status: "Run", group: "GST" },
    { code: "M9", title: "GST booked vs not booked", desc: "Purchase lines with and without input GST · likely reason per line", to: "/app/modules/gst-booked", icon: Wallet, flags: purchaseLines.filter((l) => l.reason && l.reason !== "Exempt supply" && l.reason !== "Composition vendor").length, total: purchaseLines.length, status: "Run", group: "GST" },
    { code: "M12", title: "ESIC & PF", desc: "Payroll vs ECR/ESIC challans · due dates · 7Q/14B · 36(1)(va) disallowance", to: "/app/modules/pf-esic", icon: Users, flags: payroll.map(evalPayroll).filter((m) => !m.flags[0].startsWith("OK")).length, total: payroll.length, status: "Run", group: "Payroll & customs" },
    { code: "M13", title: "Customs duty", desc: "Bills of entry · BCD/SWS/IGST per HS code · ICEGATE 2B · EPCG, AA, drawback", to: "/app/modules/customs", icon: Ship, flags: boes.map(evalBoe).filter((b) => !b.flags.includes("OK")).length, total: boes.length, status: "Run", group: "Payroll & customs" },
    { code: "M11", title: "Documents vs Trial Balance", desc: "Supporting document checklist per TB head · Verified / Pending / Discrepancy", to: "/app/modules/tb-documents", icon: ShieldCheck, flags: tbHeads.reduce((a, h) => a + h.docs.filter((d) => d.status === "Discrepancy").length, 0), total: tbHeads.length, status: "Run", group: "Governance" },
    { code: "M8", title: "Confidentiality & access", desc: "Roles, masking, client data rooms, audit log, consent, deletion", to: "/app/confidentiality", icon: Lock, flags: 0, total: 0, status: "Run", group: "Governance" },
  ];

  const groupsOrder: Mod["group"][] = ["Direct tax", "GST", "Payroll & customs", "Governance"];
  const totalFlags = mods.reduce((a, m) => a + m.flags, 0);

  return (
    <Shell>
      <div className="mx-auto max-w-[1180px]">
        <PageHeader
          eyebrow="Compliance modules"
          title="Statutory checks, one screen at a time"
          desc={`Each module follows the same four steps: Input → Results → Exceptions → Summary. ${totalFlags} open flags across ${mods.length} modules for ${"FY 2025-26"}.`}
        />

        {groupsOrder.map((g) => (
          <section key={g} className="mt-6">
            <div className="caps mb-2">{g}</div>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {mods
                .filter((m) => m.group === g)
                .map((m) => (
                  <Link key={m.code} to={m.to} className="card rise group flex flex-col p-4 transition-colors hover:border-teal/50">
                    <div className="flex items-start justify-between gap-3">
                      <span className="flex size-9 items-center justify-center rounded-md bg-teal/15 text-teal">
                        <m.icon className="size-4" />
                      </span>
                      <span className="mono text-[11px] text-muted-foreground">{m.code}</span>
                    </div>
                    <div className="mt-3 text-[15px] font-semibold leading-tight">{m.title}</div>
                    <p className="mt-1 flex-1 text-[12px] leading-relaxed text-muted-foreground">{m.desc}</p>
                    <div className="mt-3 flex items-center justify-between">
                      {m.status === "Restricted" ? (
                        <Pill state="locked">
                          <Lock className="size-3" /> Restricted
                        </Pill>
                      ) : m.total === 0 ? (
                        <Pill state="reviewed">Always on</Pill>
                      ) : m.flags === 0 ? (
                        <Pill state="resolved">No flags</Pill>
                      ) : (
                        <Pill state={m.flags > 5 ? "open" : "investigating"}>
                          {m.flags} flag{m.flags === 1 ? "" : "s"}
                        </Pill>
                      )}
                      <span className="flex items-center gap-1 text-[12px] text-muted-foreground group-hover:text-teal">
                        Open <ArrowRight className="size-3.5" />
                      </span>
                    </div>
                  </Link>
                ))}
            </div>
          </section>
        ))}
      </div>
    </Shell>
  );
}
