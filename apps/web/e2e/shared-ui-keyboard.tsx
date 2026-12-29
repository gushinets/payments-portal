import { useState } from "react";
import { createRoot } from "react-dom/client";
import type { AuthMode } from "../src/shared/ui/AuthForm";
import { Button } from "../src/shared/ui/Button";
import { CategoryFilter } from "../src/shared/ui/DiscoveryControls";
import { SegmentedTabs } from "../src/shared/ui/SegmentedTabs";

function RetryForm() {
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  return (
    <form onSubmit={async (event) => {
      event.preventDefault();
      setFailed(false);
      setLoading(true);
      const response = await fetch("/test-submit", { method: "POST" });
      setFailed(!response.ok);
      setLoading(false);
    }}>
      <input aria-label="Email" />
      <Button type="submit" loading={loading}>Отправить</Button>
      {failed && <p role="alert">Повторите попытку</p>}
    </form>
  );
}

function KeyboardControls() {
  const [category, setCategory] = useState("all");
  const [mode, setMode] = useState<AuthMode>("login");
  return (
    <section className="page-section form-grid">
      <CategoryFilter label="Категории" value={category} onChange={setCategory}
        categories={[{ id: "all", label: "Все" }, { id: "docs", label: "Документы" }]} />
      <SegmentedTabs label="Аккаунт" value={mode} onChange={setMode} tabs={[
        { value: "login", label: "Вход", panel: <RetryForm /> },
        { value: "register", label: "Регистрация", panel: <input aria-label="Имя" /> }
      ]} />
    </section>
  );
}

createRoot(document.querySelector("main")!).render(<KeyboardControls />);
