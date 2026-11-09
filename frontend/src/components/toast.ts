import { createContext, useContext } from "react";

export type Toast = { id: number; title: string; desc?: string; tone?: "success" | "info" };
export const ToastContext = createContext<{ toast: (title: string, desc?: string, tone?: Toast["tone"]) => void }>({ toast: () => {} });

export const useToast = () => useContext(ToastContext);
