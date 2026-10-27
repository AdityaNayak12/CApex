import React from "react";
import EntityTallyBinding from "./EntityTallyBinding";
import type { Entity, Exception, IngestionResult, Period } from "../types";
import { formatPeriodLabel, formatSeverity, ruleLabel } from "../utils";

interface ScrutinyWorkspaceProps {
  selectedEntity: Entity | undefined;
  periods: Period[];
  selectedPeriod: Period | null;
  ingestionResult: IngestionResult | null;
  isUploading: boolean;
  isScrutinizing: boolean;
  isLoadingExceptions: boolean;
  processedExceptions: Exception[];
  exceptionCount: number;
  criticalFindings: number;
  reviewedFindings: number;
  reviewProgress: number;
  hasRunScrutiny: boolean;
  severityFilter: string;
  statusFilter: string;
  sortBy: string;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  onDeleteEntity: () => void;
  onSelectPeriod: (period: Period) => void;
  onAddPeriod: (event: React.MouseEvent<HTMLButtonElement>) => void;
  onReuploadXlsx: (event: React.MouseEvent<HTMLButtonElement>) => void;
  onReuploadXml: (event: React.ChangeEvent<HTMLInputElement>) => void;
  onTriggerScrutiny: () => void;
  onSeverityFilterChange: (value: string) => void;
  onStatusFilterChange: (value: string) => void;
  onSortByChange: (value: string) => void;
  onReviewException: (exception: Exception) => void;
}

export default function ScrutinyWorkspace({
  selectedEntity,
  periods,
  selectedPeriod,
  ingestionResult,
  isUploading,
  isScrutinizing,
  isLoadingExceptions,
  processedExceptions,
  exceptionCount,
  criticalFindings,
  reviewedFindings,
  reviewProgress,
  hasRunScrutiny,
  severityFilter,
  statusFilter,
  sortBy,
  fileInputRef,
  onDeleteEntity,
  onSelectPeriod,
  onAddPeriod,
  onReuploadXlsx,
  onReuploadXml,
  onTriggerScrutiny,
  onSeverityFilterChange,
  onStatusFilterChange,
  onSortByChange,
  onReviewException,
}: ScrutinyWorkspaceProps) {
  return (
    <section className="flex-1 flex flex-col bg-slate-900 overflow-y-auto p-6">
      {!selectedEntity ? (
        <div className="flex-1 flex flex-col items-center justify-center text-center text-slate-500 max-w-lg mx-auto">
          <div className="bg-indigo-950/30 border border-indigo-900/40 p-6 rounded-3xl mb-4 shadow-xl">
            <svg className="w-16 h-16 text-indigo-400 mx-auto" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
            </svg>
          </div>
          <h2 className="text-xl font-bold text-slate-200 mb-2">Pre-Audit Scrutiny Dashboard</h2>
          <p className="text-sm text-slate-400 leading-relaxed">
            Select a client entity from the sidebar to review its ledger accounts, upload Tally XML files, and run the automated scrutiny rule pipeline.
          </p>
        </div>
      ) : (
        <div className="flex flex-col gap-6 flex-1">

          {/* ENTITY SUMMARY HEADER & ACTION BOARD */}
          <div className="bg-slate-950/60 rounded-2xl border border-slate-800 p-5 shadow-xl flex flex-col md:flex-row justify-between md:items-center gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <h2 className="text-2xl font-bold text-white tracking-tight m-0">{selectedEntity.name}</h2>
                <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-indigo-950 border border-indigo-800/60 text-indigo-300">
                  Materiality: ₹{selectedEntity.materiality_threshold.toLocaleString()}
                </span>
                <EntityTallyBinding entity={selectedEntity} />
                {selectedEntity.rule_pack === "manufacturing_v1" && (
                  <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-cyan-950 border border-cyan-800/60 text-cyan-300">
                    Manufacturing · v1
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400 mt-1 m-0">
                Client Workspace ID: #{selectedEntity.id}
                {selectedEntity.gstin && <> · GSTIN: {selectedEntity.gstin}</>}
              </p>
            </div>

            {/* ACTION BUTTONS */}
            <div className="flex items-center gap-3">
              <button
                onClick={onDeleteEntity}
                className="px-3.5 py-2 text-xs font-semibold text-rose-400 hover:text-rose-200 bg-rose-950/40 hover:bg-rose-900/60 border border-rose-800/60 rounded-xl transition-all cursor-pointer flex items-center gap-1.5 shadow-sm"
              >
                <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                </svg>
                Delete Workspace
              </button>
            </div>
          </div>

          {/* FINANCIAL PERIOD CONTROL BAR */}
          <div className="bg-slate-950/40 rounded-2xl border border-slate-800 p-4 flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div className="flex items-center gap-3 flex-wrap">
              <span className="text-xs font-bold text-slate-400 uppercase tracking-wider">Financial Period:</span>

              {periods.length === 0 ? (
                <span className="text-xs text-amber-400 bg-amber-950/50 border border-amber-800/60 px-3 py-1 rounded-lg">
                  No general-ledger data uploaded yet
                </span>
              ) : (
                <div className="flex items-center gap-2">
                  {periods.map((p, idx) => {
                    const isSelected = selectedPeriod?.period_start === p.period_start && selectedPeriod?.period_end === p.period_end;
                    return (
                      <button
                        key={idx}
                        onClick={() => onSelectPeriod(p)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer ${
                          isSelected
                            ? "bg-indigo-600 text-white shadow-md shadow-indigo-900/50"
                            : "bg-slate-900 text-slate-400 hover:text-slate-200 border border-slate-800"
                        }`}
                      >
                        {formatPeriodLabel(p)}
                      </button>
                    );
                  })}
                </div>
              )}

              <button
                onClick={onAddPeriod}
                className="text-xs font-semibold text-indigo-400 hover:text-indigo-300 bg-indigo-950/40 hover:bg-indigo-900/60 border border-indigo-800/50 px-2.5 py-1.5 rounded-lg transition-all cursor-pointer flex items-center gap-1"
              >
                  <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
                </svg>
                Add Period
              </button>
            </div>

            <div className="flex items-center gap-3">
              {selectedPeriod && (
                <>
                  {selectedPeriod.source === "xlsx_gl" || selectedPeriod.source === "xlsx_trial_balance" ? (
                    <button
                      onClick={onReuploadXlsx}
                      className="bg-slate-800 hover:bg-slate-700 text-slate-200 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all cursor-pointer border border-slate-700/60 flex items-center gap-1.5"
                    >
                      <svg className="w-3.5 h-3.5 text-emerald-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                      </svg>
                      Re-upload Excel ({formatPeriodLabel(selectedPeriod)})
                    </button>
                  ) : (
                    <label className="bg-slate-800 hover:bg-slate-700 text-slate-200 px-3.5 py-2 rounded-xl text-xs font-semibold transition-all cursor-pointer border border-slate-700/60 flex items-center gap-1.5">
                      <svg className="w-3.5 h-3.5 text-indigo-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12" />
                      </svg>
                      {isUploading ? "Uploading..." : `Re-upload XML (${formatPeriodLabel(selectedPeriod)})`}
                      <input
                        type="file"
                        accept=".xml"
                        onChange={onReuploadXml}
                        ref={fileInputRef}
                        disabled={isUploading}
                        className="hidden"
                      />
                    </label>
                  )}

                  <button
                    onClick={onTriggerScrutiny}
                    disabled={isScrutinizing}
                    className="bg-indigo-600 hover:bg-indigo-500 disabled:bg-indigo-900 text-white px-4 py-2 rounded-xl text-xs font-bold transition-all cursor-pointer shadow-lg shadow-indigo-950/50 flex items-center gap-1.5"
                  >
                    {isScrutinizing ? (
                      <>
                        <div className="w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin"></div>
                        <span>Running Rules...</span>
                      </>
                    ) : (
                      <>
                        <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z" />
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                        </svg>
                        <span>Run Scrutiny Rules</span>
                      </>
                    )}
                  </button>
                </>
              )}
            </div>
          </div>

          {ingestionResult && (() => {
            const report = ingestionResult.validation_report || {};
            const baseline = ingestionResult.baseline_coverage;
            const readiness = ingestionResult.readiness || "UNKNOWN";
            const ready = readiness === "READY" || readiness === "READY_WITH_WARNINGS";
            return (
              <div className={`rounded-2xl border p-4 text-xs space-y-2 ${ready ? "bg-emerald-950/30 border-emerald-800/60" : "bg-amber-950/30 border-amber-800/60"}`} role="status" aria-live="polite">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-bold uppercase tracking-wider text-slate-200">Latest import: {ingestionResult.status || "reported"}</span>
                  <span className={`font-bold uppercase tracking-wider ${ready ? "text-emerald-300" : "text-amber-300"}`}>Readiness: {readiness}</span>
                </div>
                <div className="text-slate-300">{String(report.accepted_rows ?? report.accepted ?? 0)} accepted rows · {String(report.document_count ?? 0)} documents · {ingestionResult.warnings?.length || 0} warnings · {ingestionResult.errors?.length || 0} errors</div>
                <div className="text-slate-400">Baseline: {baseline?.complete ? "complete" : baseline?.present ? "present but incomplete" : "required and not present"}{baseline?.account_count !== undefined ? ` · ${baseline.account_count} accounts` : ""}</div>
                {ingestionResult.gaps && ingestionResult.gaps.length > 0 && <div className="text-amber-200">Coverage gaps: {ingestionResult.gaps.map((gap) => `${gap.start || "?"}–${gap.end || "?"}`).join(", ")}</div>}
                {ingestionResult.errors && ingestionResult.errors.length > 0 && <div className="text-rose-200">Validation errors: {ingestionResult.errors.slice(0, 2).map(String).join("; ")}</div>}
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-xxs text-slate-500 font-mono break-all">
                  {ingestionResult.dataset_fingerprint && <span>Fingerprint: {ingestionResult.dataset_fingerprint}</span>}
                  {ingestionResult.source_batch_ids && <span>Source lineage: {ingestionResult.source_lineage?.source_family || "canonical"} · batches {ingestionResult.source_batch_ids.join(", ") || "none"}</span>}
                </div>
                {!ready && <div className="font-semibold text-amber-200">Resolve the baseline, coverage gaps, or validation errors before running scrutiny.</div>}
              </div>
            );
          })()}

          {/* SCRUTINY SUMMARY */}
          {selectedPeriod && (
            <div className="grid grid-cols-1 xl:grid-cols-[1fr_1.4fr] gap-4">
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <div className="bg-slate-950/60 border border-slate-800 rounded-2xl p-4">
                  <div className="text-2xl font-bold text-white">{selectedEntity.rule_pack === "manufacturing_v1" ? 7 : 5}</div>
                  <div className="text-xxs font-bold uppercase tracking-wider text-slate-500 mt-1">Deterministic checks</div>
                </div>
                <div className="bg-slate-950/60 border border-slate-800 rounded-2xl p-4">
                  <div className="text-2xl font-bold text-white">{exceptionCount}</div>
                  <div className="text-xxs font-bold uppercase tracking-wider text-slate-500 mt-1">Material findings</div>
                </div>
                <div className="bg-slate-950/60 border border-rose-900/60 rounded-2xl p-4">
                  <div className="text-2xl font-bold text-rose-300">{criticalFindings}</div>
                  <div className="text-xxs font-bold uppercase tracking-wider text-slate-500 mt-1">Critical findings</div>
                </div>
                <div className="bg-slate-950/60 border border-emerald-900/60 rounded-2xl p-4">
                  <div className="text-2xl font-bold text-emerald-300">{reviewProgress}%</div>
                  <div className="text-xxs font-bold uppercase tracking-wider text-slate-500 mt-1">Review complete</div>
                </div>
              </div>

              <div className="bg-slate-950/60 border border-slate-800 rounded-2xl p-4 flex flex-col justify-center">
                <div className="flex items-center justify-between gap-2 text-xs">
                  {[
                    ["1", "Data imported", true],
                    ["2", "Scrutiny complete", hasRunScrutiny],
                    ["3", "Auditor review", reviewedFindings > 0],
                    ["4", "Ready to finalise", exceptionCount > 0 && reviewedFindings === exceptionCount],
                  ].map(([number, label, complete], index) => (
                    <React.Fragment key={String(label)}>
                      <div className={`flex flex-col items-center gap-2 text-center ${complete ? "text-emerald-300" : "text-slate-500"}`}>
                        <span className={`w-7 h-7 rounded-full border flex items-center justify-center font-bold ${complete ? "bg-emerald-950 border-emerald-700" : "bg-slate-900 border-slate-700"}`}>
                          {complete ? "✓" : number}
                        </span>
                        <span className="font-semibold whitespace-nowrap">{label}</span>
                      </div>
                      {index < 3 && <div className={`h-px flex-1 ${complete ? "bg-emerald-800" : "bg-slate-800"}`} />}
                    </React.Fragment>
                  ))}
                </div>
                <div className="mt-3 pt-3 border-t border-slate-800 flex justify-between text-xxs uppercase tracking-wider text-slate-500">
                  <span>Source: {selectedPeriod.source === "tally_xml" ? "Tally XML" : selectedPeriod.source || "Imported data"}</span>
                  <span>
                    Materiality-aware · {selectedEntity.rule_pack === "manufacturing_v1" ? "Core + Manufacturing v1" : "Core v1"}
                  </span>
                </div>
              </div>
            </div>
          )}

          {/* AUDIT EXCEPTIONS SECTION */}
          <div className="flex-1 flex flex-col bg-slate-950/60 rounded-2xl border border-slate-800 p-5 shadow-xl overflow-hidden">

            {/* TOOLBAR: FILTERS & SORTING */}
            <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4 mb-5 pb-4 border-b border-slate-800/80">
              <div>
                <h3 className="text-base font-bold text-white tracking-tight m-0 flex items-center gap-2">
                  <span>Audit Exception Register</span>
                  {selectedPeriod && (
                    <span className="text-xs font-medium text-slate-400 bg-slate-900 px-2.5 py-0.5 rounded-full border border-slate-800">
                      {formatPeriodLabel(selectedPeriod)}
                    </span>
                  )}
                </h3>
                <p className="text-xs text-slate-400 mt-0.5 m-0">Flagged anomalies requiring audit review and documentation</p>
              </div>

              <div className="flex items-center gap-3 flex-wrap text-xs">

                {/* Severity Filter */}
                <div className="flex items-center gap-1.5 bg-slate-900 px-3 py-1.5 rounded-xl border border-slate-800">
                  <span className="text-slate-500 font-semibold uppercase tracking-wider text-xxs">Severity:</span>
                  <select
                    value={severityFilter}
                    onChange={(e) => onSeverityFilterChange(e.target.value)}
                    className="bg-transparent text-slate-200 font-semibold focus:outline-none cursor-pointer"
                  >
                    <option value="all" className="bg-slate-900 text-slate-200">All Severities</option>
                    <option value="critical" className="bg-slate-900 text-slate-200">Critical Only</option>
                    <option value="warning" className="bg-slate-900 text-slate-200">Warning Only</option>
                    <option value="info" className="bg-slate-900 text-slate-200">Info Only</option>
                  </select>
                </div>

                {/* Status Filter */}
                <div className="flex items-center gap-1.5 bg-slate-900 px-3 py-1.5 rounded-xl border border-slate-800">
                  <span className="text-slate-500 font-semibold uppercase tracking-wider text-xxs">Status:</span>
                  <select
                    value={statusFilter}
                    onChange={(e) => onStatusFilterChange(e.target.value)}
                    className="bg-transparent text-slate-200 font-semibold focus:outline-none cursor-pointer"
                  >
                    <option value="all" className="bg-slate-900 text-slate-200">All Statuses</option>
                    <option value="PENDING" className="bg-slate-900 text-slate-200">Pending Only</option>
                    <option value="REVIEWED" className="bg-slate-900 text-slate-200">Reviewed Only</option>
                    <option value="CLEARED" className="bg-slate-900 text-slate-200">Cleared Only</option>
                  </select>
                </div>

                {/* Sort By */}
                <div className="flex items-center gap-1.5 bg-slate-900 px-3 py-1.5 rounded-xl border border-slate-800">
                  <span className="text-slate-500 font-semibold uppercase tracking-wider text-xxs">Sort:</span>
                  <select
                    value={sortBy}
                    onChange={(e) => onSortByChange(e.target.value)}
                    className="bg-transparent text-slate-200 font-semibold focus:outline-none cursor-pointer"
                  >
                    <option value="severity" className="bg-slate-900 text-slate-200">Severity (High to Low)</option>
                    <option value="account" className="bg-slate-900 text-slate-200">Ledger Account</option>
                    <option value="rule" className="bg-slate-900 text-slate-200">Scrutiny Rule Name</option>
                  </select>
                </div>
              </div>
            </div>

            {/* TABLE OF EXCEPTIONS */}
            <div className="flex-1 overflow-y-auto">
              {isLoadingExceptions ? (
                <div className="h-48 flex flex-col items-center justify-center text-slate-500 gap-2">
                  <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin"></div>
                  <span className="text-xs">Loading exception items...</span>
                </div>
              ) : processedExceptions.length === 0 ? (
                <div className="h-48 flex flex-col items-center justify-center text-slate-500 text-center border-2 border-dashed border-slate-850 rounded-2xl p-6">
                  <svg className="w-10 h-10 text-slate-700 mb-2" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                  <p className="text-sm font-semibold text-slate-400 m-0">No Audit Exceptions Found</p>
                  <p className="text-xs text-slate-600 mt-1 m-0">
                    {!hasRunScrutiny
                      ? "Click 'Run Scrutiny Rules' above to analyze ledger trial balances against accounting principles."
                      : "All accounts cleared scrutiny checks without matching any rule exception patterns."}
                  </p>
                </div>
              ) : (
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-slate-400 font-semibold uppercase tracking-wider text-xxs bg-slate-900/60 sticky top-0 z-10">
                      <th className="py-3 px-4">Severity</th>
                      <th className="py-3 px-4">Scope / Ledger Account</th>
                      <th className="py-3 px-4">Scrutiny Rule</th>
                      <th className="py-3 px-4">Exception Description</th>
                      <th className="py-3 px-4">Status</th>
                      <th className="py-3 px-4 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-850">
                    {processedExceptions.map((exc) => {
                      const isCritical = exc.severity.toLowerCase() === "critical" || exc.severity.toLowerCase() === "error";
                      const isWarning = exc.severity.toLowerCase() === "warning";

                      return (
                        <tr key={exc.id} className="hover:bg-slate-900/50 transition-colors group">

                          {/* Severity Badge */}
                          <td className="py-3 px-4 whitespace-nowrap">
                            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xxs font-bold uppercase tracking-wider ${
                              isCritical
                                ? "bg-rose-950 text-rose-300 border border-rose-800/60"
                                : isWarning
                                ? "bg-amber-950 text-amber-300 border border-amber-800/60"
                                : "bg-blue-950 text-blue-300 border border-blue-800/60"
                            }`}>
                              {formatSeverity(exc.severity)}
                            </span>
                          </td>

                          {/* Ledger Account */}
                          <td className="py-3 px-4 font-bold text-slate-200 whitespace-nowrap">
                            {exc.ledger_account_name || (
                              <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xxs font-bold uppercase tracking-wider text-slate-300 bg-slate-800 border border-slate-700">
                                Entity-wide
                              </span>
                            )}
                          </td>

                          {/* Rule Name */}
                          <td className="py-3 px-4 font-semibold text-indigo-300 whitespace-nowrap">
                            <div>{ruleLabel(exc.rule_name)}</div>
                            <div className="text-xxs font-normal text-slate-600 mt-0.5">{exc.rule_name}</div>
                            {exc.rule_name.startsWith("manufacturing_") && (
                              <span className="inline-flex mt-1 px-2 py-0.5 rounded-full text-xxs font-bold uppercase tracking-wider bg-cyan-950 text-cyan-300 border border-cyan-800/60">
                                Manufacturing scrutiny
                              </span>
                            )}
                          </td>

                          {/* Message */}
                          <td className="py-3 px-4 text-slate-300 max-w-xs truncate" title={exc.message}>
                            {exc.message}
                          </td>

                          {/* Status Badge */}
                          <td className="py-3 px-4 whitespace-nowrap">
                            <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xxs font-bold ${
                              exc.status === "CLEARED"
                                ? "bg-emerald-950 text-emerald-300 border border-emerald-800/60"
                                : exc.status === "REVIEWED"
                                ? "bg-indigo-950 text-indigo-300 border border-indigo-800/60"
                                : "bg-slate-800 text-slate-400 border border-slate-700"
                            }`}>
                              {exc.status}
                            </span>
                          </td>

                          {/* Action Button */}
                          <td className="py-3 px-4 text-right whitespace-nowrap">
                            <button
                              onClick={() => onReviewException(exc)}
                              className="text-xs font-semibold text-indigo-400 hover:text-indigo-300 bg-indigo-950/40 hover:bg-indigo-900/60 border border-indigo-800/50 px-3 py-1 rounded-lg transition-all cursor-pointer"
                            >
                              Review Workpaper
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </div>

        </div>
      )}
    </section>
  );
}
