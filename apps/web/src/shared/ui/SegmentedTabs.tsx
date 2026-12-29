"use client";

import { type KeyboardEvent, type ReactNode, useId, useRef } from "react";

type SegmentedTabsProps<T extends string> = {
  label: string;
  tabs: readonly { value: T; label: string; panel: ReactNode }[];
  value: NoInfer<T>;
  onChange: (value: T) => void;
};

export function SegmentedTabs<T extends string>({ label, tabs, value, onChange }: SegmentedTabsProps<T>) {
  const id = useId();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);

  function select(next: T) {
    if (next !== value) onChange(next);
  }

  function navigate(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let next: number;
    switch (event.key) {
      case "ArrowLeft":
        next = (index + tabs.length - 1) % tabs.length;
        break;
      case "ArrowRight":
        next = (index + 1) % tabs.length;
        break;
      case "Home":
        next = 0;
        break;
      case "End":
        next = tabs.length - 1;
        break;
      default:
        return;
    }
    event.preventDefault();
    buttons.current[next]?.focus();
    select(tabs[next].value);
  }

  return (
    <div className="segmented-tabs">
      <div className="segmented-list" role="tablist" aria-label={label}>
        {tabs.map((tab, index) => (
          <button
            key={tab.value}
            ref={(button) => { buttons.current[index] = button; }}
            type="button"
            role="tab"
            id={`${id}-tab-${index}`}
            aria-controls={`${id}-panel-${index}`}
            aria-selected={tab.value === value}
            tabIndex={tab.value === value ? 0 : -1}
            onKeyDown={(event) => navigate(event, index)}
            onClick={() => select(tab.value)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      {tabs.map((tab, index) => (
        <div
          key={tab.value}
          role="tabpanel"
          id={`${id}-panel-${index}`}
          aria-labelledby={`${id}-tab-${index}`}
          hidden={tab.value !== value}
        >
          {/* Inactive fields must not participate in validation or submission. */}
          {tab.value === value && tab.panel}
        </div>
      ))}
    </div>
  );
}
