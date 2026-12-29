"use client";

import { DiscoveryIcon } from "./DiscoveryIcon";
import { useId, useRef } from "react";
import { Button, ButtonVariant } from "./Button";
import { accentStyle, type ProductMark } from "./ProductCard";

type Option = { id: string; label: string };

type TaskNavigationProps = {
  label: string;
  tasks: readonly (Option & ProductMark)[];
  onSelect: (id: string) => void;
};

export function TaskNavigation({ label, tasks, onSelect }: TaskNavigationProps) {
  const labelId = useId();
  return (
    <nav className="task-navigation" aria-labelledby={labelId}>
      <span id={labelId}>{label}</span>
      <ul>
        {tasks.map(({ id, label, accent, icon }) => (
          <li key={id}>
            <Button
              type="button"
              variant={ButtonVariant.Secondary}
              className="task-button"
              style={accentStyle(accent)}
              onClick={() => onSelect(id)}
            >
              <span className="product-icon product-icon--sm" aria-hidden="true">{icon}</span>
              <span>{label}</span>
            </Button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

type SearchFieldProps = {
  label: string;
  placeholder: string;
  clearLabel: string;
  value: string;
  onChange: (value: string) => void;
};

export function SearchField({ label, placeholder, clearLabel, value, onChange }: SearchFieldProps) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <div className="search-field" role="search" aria-label={label}>
      <DiscoveryIcon name="search" />
      <input
        ref={input}
        className="control"
        type="search"
        aria-label={label}
        autoComplete="off"
        placeholder={placeholder}
        value={value}
        onChange={(event) => onChange(event.currentTarget.value)}
      />
      {value !== "" && (
        <button
          type="button"
          aria-label={clearLabel}
          onClick={() => {
            onChange("");
            input.current?.focus();
          }}
        >
          <DiscoveryIcon name="close" />
        </button>
      )}
    </div>
  );
}

type CategoryFilterProps = {
  label: string;
  categories: readonly (Option & { count?: number })[];
  value: string;
  onChange: (id: string) => void;
};

export function CategoryFilter({ label, categories, value, onChange }: CategoryFilterProps) {
  return (
    <div className="chip-group" role="group" aria-label={label}>
      {categories.map(({ id, label, count }) => (
        <button
          key={id}
          type="button"
          className="chip"
          aria-pressed={id === value}
          onFocus={({ currentTarget }) => {
            if (currentTarget.matches(":focus-visible")) {
              currentTarget.scrollIntoView({ block: "nearest", inline: "nearest" });
            }
          }}
          onClick={() => onChange(id)}
        >
          <span>{label}</span>
          {count != null && <span className="chip__count">{count}</span>}
        </button>
      ))}
    </div>
  );
}
