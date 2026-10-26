import { createContext, useCallback, useContext, useState } from "react";
import { CheckCircle2, Info, X } from "lucide-react";
import { cn } from "@/lib/utils";

type Toast = { id: number; title: string; desc?: string; tone?: "success" | "info" };
const Ctx = createContext<{ toast: (title: string, desc?: string, tone?: Toast["tone"]) => void }>({ toast: () => {} });

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const toast = useCallback((title: string, desc?: string, tone: Toast["tone"] = "success") => {
    const id = Date.now() + Math.random();
    setItems((s) => [...s, { id, title, desc, tone }]);
    setTimeout(() => setItems((s) => s.filter((t) => t.id !== id)), 3800);
  }, []);
  return (
    <Ctx.Provider value={{ toast }}>
      {children}
      <div role="status" aria-live="polite" className="pointer-events-none fixed bottom-14 right-5 z-[60] flex w-[340px] flex-col gap-2">
        {items.map((t) => (
          <div key={t.id} className="pointer-events-auto card rise flex items-start gap-3 p-3 shadow-lg">
            {t.tone === "info" ? <Info className="mt-0.5 size-4 shrink-0 text-teal" /> : <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success" />}
            <div className="min-w-0 flex-1">
              <div className="text-[13px] font-semibold">{t.title}</div>
              {t.desc && <div className={cn("mt-0.5 text-[12px] text-muted-foreground")}>{t.desc}</div>}
            </div>
            <button onClick={() => setItems((s) => s.filter((x) => x.id !== t.id))} className="text-muted-foreground hover:text-foreground">
              <X className="size-3.5" />
            </button>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}

export const useToast = () => useContext(Ctx);
