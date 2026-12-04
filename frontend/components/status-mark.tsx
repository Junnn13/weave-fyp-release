import { humanize } from "@/lib/format";

export function StatusMark({ value }: { value: string }) {
  const normalized = value.toLowerCase();
  return (
    <span className={`status-mark status-${normalized}`}>
      <span aria-hidden="true" className="status-dot" />
      {humanize(value)}
    </span>
  );
}
