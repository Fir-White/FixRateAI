import { useState } from "react";
import type { InstructionPart } from "@/shared/api/technicalInstructions";
import { Button } from "@/shared/ui/Button";
import { Callout } from "@/shared/ui/Callout";

const PARTS_PER_PAGE = 50;

export function InstructionContent({ parts, warnings }: { parts: InstructionPart[]; warnings: string[] }) {
  const [offset, setOffset] = useState(0);
  return <div className="space-y-3">
    {warnings.map((warning, index) => <Callout key={index} tone="warning">{warning}</Callout>)}
    {parts.slice(offset, offset + PARTS_PER_PAGE).map((part, index) => <div key={offset + index} className="min-w-0 break-words">
      {(part.section || part.page) && <h4 className="text-sm font-semibold">
        {[part.section, part.page && `Страница ${part.page}`].filter(Boolean).join(" · ")}
      </h4>}
      <p className="whitespace-pre-wrap text-sm leading-6">{part.text}</p>
    </div>)}
    {parts.length > PARTS_PER_PAGE && <div className="flex flex-wrap gap-2">
      <Button variant="ghost" onClick={() => setOffset(n => n - PARTS_PER_PAGE)} disabled={!offset}>Предыдущие разделы</Button>
      <Button variant="ghost" onClick={() => setOffset(n => n + PARTS_PER_PAGE)} disabled={offset + PARTS_PER_PAGE >= parts.length}>Следующие разделы</Button>
    </div>}
  </div>;
}
