import { Link } from "wouter";
import { ArrowRight, BookOpen, ChevronDown } from "lucide-react";
import { boldRuns, guideFor } from "../lib/live/guide";

const LINK = "text-[#2f666a] dark:text-[#9ccfd2]"; // teal itself is too faint for small text on a light card
const PANEL = "bg-[color-mix(in_srgb,#76abae_16%,var(--card))]";

function Text({ children }: { children: string }) {
  return boldRuns(children).map((run, i) => (i % 2 ? <strong key={i}>{run}</strong> : run));
}

function Part({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="mb-1.5 font-bold">{title}</h3>
      {children}
    </div>
  );
}

/** The "Show steps" tab above a page. Closed until clicked, and closed again on the next page. */
export function PageGuide({ path, role }: { path: string; role: string | null }) {
  const guide = guideFor(path, role);
  if (!guide) return null;
  return (
    <details key={path} className="group/guide -mt-2 mb-4 text-[13px]">
      <summary
        className={`${LINK} group-open/guide:bg-[color-mix(in_srgb,#76abae_16%,var(--card))] relative flex h-9 w-fit cursor-pointer list-none items-center gap-2 rounded-md border bg-card px-3 font-semibold select-none hover:bg-elevated group-open/guide:-mb-px group-open/guide:rounded-b-none group-open/guide:border-teal/45 group-open/guide:border-b-transparent [&::-webkit-details-marker]:hidden`}
      >
        <BookOpen className="size-4" />
        <span className="group-open/guide:hidden">Show steps</span>
        <span className="hidden group-open/guide:inline">Hide steps</span>
        <ChevronDown className="size-3.5 group-open/guide:rotate-180" />
      </summary>
      <section aria-label="Steps for this page" className={`${PANEL} rounded-[10px] rounded-tl-none border border-teal/45 px-5 py-4 leading-relaxed`}>
        <h2 className="max-w-[900px] text-base font-bold text-pretty">{guide.purpose}</h2>
        <div className="mt-3 grid gap-x-8 gap-y-5 @3xl:grid-cols-3">
          <Part title="Steps">
            <ol className="space-y-2">
              {guide.steps.map((step, i) => (
                <li key={step} className="flex gap-2.5">
                  <span className={`${LINK} mono font-semibold`}>{i + 1}</span>
                  <span className="text-pretty">
                    <Text>{step}</Text>
                  </span>
                </li>
              ))}
            </ol>
          </Part>
          <div className="space-y-4">
            {guide.before && (
              <Part title="Before you start">
                <p>
                  <Text>{guide.before}</Text>
                </p>
              </Part>
            )}
            <Part title="Done when">
              <p>
                <Text>{guide.done}</Text>
              </p>
              {guide.next && (
                <Link to={guide.next.to} className={`${LINK} mt-2 inline-flex items-center gap-1.5 font-semibold hover:underline`}>
                  Next: {guide.next.label} <ArrowRight className="size-3.5" />
                </Link>
              )}
            </Part>
          </div>
          <Part title="Good to know">
            <div className="space-y-2">
              {guide.know.map((point) => (
                <p key={point}>
                  <Text>{point}</Text>
                </p>
              ))}
            </div>
          </Part>
        </div>
        {guide.table && (
          <details className="mt-4">
            <summary className={`${LINK} w-fit cursor-pointer font-semibold`}>{guide.table.question}</summary>
            <div className="mt-2 overflow-x-auto">
              <table className="w-full text-left">
                <thead>
                  <tr className="border-b border-teal/45">
                    {guide.table.head.map((h) => (
                      <th key={h} scope="col" className="py-2 pr-4 font-bold">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {guide.table.rows.map((row) => (
                    <tr key={row[0]} className="border-b border-teal/25 last:border-0">
                      {row.map((cell) => (
                        <td key={cell} className="py-2 pr-4 align-top">
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </section>
    </details>
  );
}
