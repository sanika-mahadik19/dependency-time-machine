"use client";

import { Fragment, useState } from "react";
import { Check, Copy } from "lucide-react";

function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
  return parts.map((part, i) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length >= 2) {
      return (
        <code
          key={i}
          className="rounded bg-slate-200/80 px-1 py-0.5 font-mono text-[11px] text-sky-700 dark:bg-slate-800 dark:text-sky-300"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length >= 4) {
      return (
        <strong key={i} className="font-semibold text-slate-950 dark:text-white">
          {part.slice(2, -2)}
        </strong>
      );
    }
    return <Fragment key={i}>{part}</Fragment>;
  });
}

function CodeBlock({ code, lang }: { code: string; lang: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard write may be blocked outside secure contexts
    }
  };

  return (
    <div className="my-2 overflow-hidden rounded-xl border border-slate-700 bg-slate-950">
      <div className="flex items-center justify-between border-b border-slate-800 px-3 py-1 text-[10px] uppercase text-slate-400">
        <span>{lang || "code"}</span>
        <button
          type="button"
          onClick={() => void handleCopy()}
          className="inline-flex items-center gap-1 hover:text-white"
        >
          {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-[11px] leading-relaxed text-slate-200">
        {code}
      </pre>
    </div>
  );
}

export function SafeMarkdown({ content }: { content: string }) {
  const blocks = content.split(/```/g);

  return (
    <div className="space-y-2 text-xs leading-relaxed">
      {blocks.map((block, idx) => {
        if (idx % 2 === 1) {
          const firstNewline = block.indexOf("\n");
          const lang = firstNewline >= 0 ? block.slice(0, firstNewline).trim() : "";
          const code = firstNewline >= 0 ? block.slice(firstNewline + 1) : block;
          return <CodeBlock key={idx} code={code.trimEnd()} lang={lang} />;
        }

        const lines = block.split("\n");
        return (
          <div key={idx} className="space-y-1.5">
            {lines.map((line, lIdx) => {
              const trimmed = line.trim();
              if (!trimmed) return null;
              if (trimmed.startsWith("### ")) {
                return (
                  <h4
                    key={lIdx}
                    className="pt-1 text-xs font-bold text-slate-900 dark:text-sky-300"
                  >
                    {renderInline(trimmed.slice(4))}
                  </h4>
                );
              }
              if (trimmed.startsWith("## ") || trimmed.startsWith("# ")) {
                const body = trimmed.replace(/^#+\s*/, "");
                return (
                  <h3
                    key={lIdx}
                    className="pt-1 text-sm font-bold text-slate-900 dark:text-white"
                  >
                    {renderInline(body)}
                  </h3>
                );
              }
              if (trimmed.startsWith("> ")) {
                return (
                  <div
                    key={lIdx}
                    className="border-l-2 border-sky-500/60 pl-2.5 text-[11px] italic text-slate-500 dark:text-slate-400"
                  >
                    {renderInline(trimmed.slice(2))}
                  </div>
                );
              }
              if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
                return (
                  <div key={lIdx} className="flex gap-2 pl-1">
                    <span className="text-sky-500">•</span>
                    <span className="min-w-0 flex-1">{renderInline(trimmed.slice(2))}</span>
                  </div>
                );
              }
              return <p key={lIdx}>{renderInline(trimmed)}</p>;
            })}
          </div>
        );
      })}
    </div>
  );
}
