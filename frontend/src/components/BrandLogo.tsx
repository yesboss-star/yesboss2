import { cn } from "@/lib/utils";

/** The YesBoss logo. "full" is the Y with the YesBoss wordmark; "mark" is the Y on its own.
 *  The full logo has two versions (dark text for light screens, ivory text for dark screens); the page theme picks which
 *  one shows (see .brand-on-light / .brand-on-dark in globals.css). The files live in public/brand. */
export function BrandLogo({ variant = "full", className }: { variant?: "full" | "mark"; className?: string }) {
  if (variant === "mark") {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src="/brand/yesboss-mark.svg" alt="YesBoss" className={cn("flex-shrink-0", className)} />;
  }
  return (
    <span className={cn("inline-flex flex-shrink-0 items-center", className)}>
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/brand/yesboss-logo-light-mode.svg" alt="YesBoss" className="brand-on-light h-full w-auto" />
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src="/brand/yesboss-logo-dark-mode.svg" alt="" aria-hidden="true" className="brand-on-dark h-full w-auto" />
    </span>
  );
}
