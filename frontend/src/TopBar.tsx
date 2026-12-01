import type { ReactNode, Ref } from 'react';
import { ArrowLeft, ChevronRight } from 'lucide-react';

export type Crumb = { label: string; go?: () => void };

export function TopBar({ title, ancestors, back, children, titleRef }: {
  title: string;
  titleRef: Ref<HTMLHeadingElement>;
  ancestors: Crumb[];
  back?: Crumb;
  children?: ReactNode;
}) {
  return <header className="topbar">
    <div className="topbar-location">
      {back?.go && <button type="button" className="topbar-back" onClick={back.go} aria-label={`返回${back.label}`} title={`返回${back.label}`}>
        <ArrowLeft size={16} aria-hidden="true" />
      </button>}
      <nav className="crumbbar" aria-label="面包屑">
        <ol>
          {ancestors.map(({ label, go }, index) => <li key={index}>
            {go ? <button type="button" onClick={go}>{label}</button> : <span>{label}</span>}
            <ChevronRight size={14} aria-hidden="true" />
          </li>)}
          <li aria-current="page"><h1 ref={titleRef} tabIndex={-1}>{title}</h1></li>
        </ol>
      </nav>
    </div>
    <div className="topbar-actions">{children}</div>
  </header>;
}
