import type { ReactNode } from "react";

function SymbolIcon({ children }: { children: ReactNode }) {
  return <svg className="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>;
}

export function BriefIcon() {
  return (
    <SymbolIcon>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h4" />
      <path d="M14 3v5h5" />
      <path d="M19 8v2" />
      <circle cx="16" cy="16" r="3" />
      <path d="m21 21-2.8-2.8" />
    </SymbolIcon>
  );
}

export function ProposalIcon() {
  return (
    <SymbolIcon>
      <path d="M21 3 10 14" />
      <path d="m21 3-7 18-4-7-7-4z" />
    </SymbolIcon>
  );
}

export function UpdateIcon() {
  return (
    <SymbolIcon>
      <path d="M21 12a8 8 0 0 1-11.8 7L4 20l1.1-4.6A8 8 0 1 1 21 12z" />
      <path d="M8.5 10.5h7M8.5 13.5h4" />
    </SymbolIcon>
  );
}

export function AcceptanceIcon() {
  return (
    <SymbolIcon>
      <rect x="5" y="4" width="14" height="17" rx="2" />
      <path d="M9 4V3h6v1" />
      <path d="m9 13 2 2 4-4" />
    </SymbolIcon>
  );
}

export function SummaryIcon() {
  return (
    <SymbolIcon>
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      <path d="M14 3v5h5" />
      <path d="M9 12h6M9 15.5h6M9 19h3" />
    </SymbolIcon>
  );
}

export function PromptIcon() {
  return (
    <SymbolIcon>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="m7 9.5 3 2.5-3 2.5" />
      <path d="M12.5 15H17" />
    </SymbolIcon>
  );
}

export function BriefcaseIcon() {
  return (
    <SymbolIcon>
      <rect x="3" y="7" width="18" height="13" rx="2" />
      <path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2" />
      <path d="M3 13h18" />
    </SymbolIcon>
  );
}
