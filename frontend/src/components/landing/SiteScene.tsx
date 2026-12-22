import type { ReactNode } from "react";

export type SiteChapter = "network" | "analysis" | "receipt" | "quiet";

export function SiteScene({
  as: Tag = "section", chapter, className = "", id, labelledBy, children,
}: {
  as?: "section" | "header" | "footer" | "div";
  chapter: SiteChapter;
  className?: string;
  id?: string;
  labelledBy?: string;
  children: ReactNode;
}) {
  return (
    <Tag className={`site-scene ${className}`} data-site-chapter={chapter} id={id} aria-labelledby={labelledBy}>
      <div className="site-atmosphere" aria-hidden="true">
        <div className="site-story-grid" />
        <div className="site-story-floor" />
        <div className="site-story-routes"><i /><i /><i /></div>
        <div className="site-story-spotlight" />
        <div className="site-story-shade" />
      </div>
      {children}
    </Tag>
  );
}
