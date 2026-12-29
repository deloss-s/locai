import { openUrl } from "@tauri-apps/plugin-opener";
import { Check, Copy } from "lucide-react";
import { memo, useRef, useState, type ComponentProps } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";
import { blocks } from "./blocks";

export function CopyButton({ text, label = "Copy" }: { text: () => string; label?: string }) {
  const [done, setDone] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(text());
    setDone(true);
    setTimeout(() => setDone(false), 1200);
  };
  return (
    <button className="icon small" title={label} aria-label={done ? "Copied" : label} onClick={copy}>
      {done ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />}
    </button>
  );
}

function Code({ node: _, children, ...props }: ComponentProps<"pre"> & { node?: unknown }) {
  const ref = useRef<HTMLPreElement>(null);
  const language = /language-([\w+#-]+)/.exec((children as { props?: { className?: string } })?.props?.className ?? "")?.[1];
  return (
    <div className="code">
      <div className="head">
        <span>{language ?? "text"}</span>
        <CopyButton text={() => ref.current?.textContent ?? ""} label="Copy code" />
      </div>
      <pre ref={ref} {...props}>
        {children}
      </pre>
    </div>
  );
}

function Link({ href, children }: ComponentProps<"a">) {
  const safe = href?.startsWith("https://");
  return (
    <button className="link" title={href} disabled={!safe} onClick={() => openUrl(href!)}>
      {children}
    </button>
  );
}

// HTML inside answers is shown as text, and pictures are not loaded: an answer must not reach the network.
const Picture = ({ alt }: ComponentProps<"img">) => <em>{alt || "picture"}</em>;

const COMPONENTS = { pre: Code, a: Link, img: Picture };
const PLUGINS = { remark: [remarkGfm], rehype: [[rehypeHighlight, { detect: false }] as [typeof rehypeHighlight, object]] };

const Piece = memo(({ text }: { text: string }) => (
  <ReactMarkdown remarkPlugins={PLUGINS.remark} rehypePlugins={PLUGINS.rehype} components={COMPONENTS}>
    {text}
  </ReactMarkdown>
));

export const Markdown = memo(({ text }: { text: string }) => (
  <div className="markdown">{blocks(text).map((piece, i) => <Piece key={i} text={piece} />)}</div>
));
