import { useState, type InputHTMLAttributes } from "react";
import { Eye, EyeOff } from "lucide-react";

// A password field with a show/hide toggle. `className` styles the input; extra space on the right fits the button.
export default function PasswordInput({ className = "", ...props }: Omit<InputHTMLAttributes<HTMLInputElement>, "type">) {
  const [shown, setShown] = useState(false);
  return (
    <div className="relative">
      <input {...props} type={shown ? "text" : "password"} className={`${className} pr-10`} />
      {/* top-2 = the callers' mt-1 on the input + 4px inset. shortcut: breaks if a caller drops mt-1. */}
      <button
        type="button"
        onClick={() => setShown((value) => !value)}
        aria-label={shown ? "Hide password" : "Show password"}
        aria-pressed={shown}
        className="absolute bottom-1 right-1 top-2 flex w-8 items-center justify-center rounded bg-background text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:text-foreground"
      >
        {shown ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
      </button>
    </div>
  );
}
