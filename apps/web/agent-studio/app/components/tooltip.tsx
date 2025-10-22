"use client";

interface TooltipProps {
  tip: string;
  children: React.ReactNode;
}

export function Tooltip({ tip, children }: TooltipProps) {
  return (
    <div className="group relative inline-block">
      {children}
      <div className="pointer-events-none absolute -top-2 left-1/2 -translate-x-1/2 -translate-y-full opacity-0 transition-opacity group-hover:opacity-100">
        <div className="rounded-lg bg-neutral-900 dark:bg-white px-3 py-2 text-sm text-white dark:text-neutral-900">
          {tip}
        </div>
        <div className="absolute left-1/2 top-full h-2 w-2 -translate-x-1/2 -translate-y-1/2 rotate-45 bg-neutral-900 dark:bg-white" />
      </div>
    </div>
  );
}