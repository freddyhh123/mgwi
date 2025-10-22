"use client";

export interface SectionProps {
  title: string;
  children: React.ReactNode;
  subtitle?: string;
}

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  loading?: boolean;
  variant?: "primary" | "secondary" | "danger";
}

export function Section({ title, children, subtitle }: SectionProps) {
  return (
    <div className="bg-white/70 dark:bg-neutral-900/70 backdrop-blur border border-neutral-200/60 dark:border-neutral-800 rounded-2xl p-6 shadow-sm">
      <div className="mb-4">
        <h2 className="text-xl font-semibold tracking-tight">{title}</h2>
        {subtitle && <p className="text-sm text-neutral-500 mt-1">{subtitle}</p>}
      </div>
      {children}
    </div>
  );
}

export function Label({ children }: { children: React.ReactNode }) {
  return <label className="text-sm font-medium text-neutral-700 dark:text-neutral-300">{children}</label>;
}

export function Input(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      {...props}
      className={`w-full rounded-xl border border-neutral-300 dark:border-neutral-700 bg-white/70 dark:bg-neutral-800 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-neutral-800/20 dark:focus:ring-white/20 ${props.className || ""}`}
    />
  );
}

export function Textarea(props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      {...props}
      className={`w-full rounded-xl border border-neutral-300 dark:border-neutral-700 bg-white/70 dark:bg-neutral-800 px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-neutral-800/20 dark:focus:ring-white/20 ${props.className || ""}`}
    />
  );
}

export function Button({ loading, children, variant = "primary", ...props }: ButtonProps) {
  const styles = {
    primary: "bg-neutral-900 text-white dark:bg-white dark:text-neutral-900",
    secondary: "bg-white text-neutral-900 dark:bg-neutral-800 dark:text-white",
    danger: "bg-red-500 text-white"
  };
  
  return (
    <button
      {...props}
      disabled={props.disabled || loading}
      className={`inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2 text-sm font-medium border border-neutral-300 dark:border-neutral-700 hover:opacity-90 disabled:opacity-50 ${styles[variant]} ${props.className || ""}`}
    >
      {loading && <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/70 border-t-transparent" />}
      {children}
    </button>
  );
}