import { FileSearch, Send } from "lucide-react";
import { renderToStaticMarkup } from "react-dom/server";
import en from "../src/messages/en.json";
import ru from "../src/messages/ru.json";
import { Button, ButtonVariant } from "../src/shared/ui/Button";
import { CategoryFilter, SearchField, TaskNavigation } from "../src/shared/ui/DiscoveryControls";
import { ProductCard, ProductGrid } from "../src/shared/ui/ProductCard";
import { SegmentedTabs } from "../src/shared/ui/SegmentedTabs";
import { PasswordField, TextField } from "../src/shared/ui/TextField";

const messages = { en, ru };

// Static visual states only. FormControls and DiscoveryControls mount the
// interactive components and exercise their parent-owned state in Vitest.
export function renderSharedUi(locale: keyof typeof messages) {
  const auth = messages[locale].Auth;
  const russian = locale === "ru";
  const open = russian ? "Открыть" : "Open";
  const tasks = [
    {
      id: "brief_decoder", icon: <FileSearch />, accent: "--product-brief-decoder",
      label: russian ? "Разобрать бриф" : "Review a brief",
      description: russian ? "Соберите требования проекта." : "Collect project requirements.",
      preview: russian ? "Цель проекта и сроки" : "Project goals and timeline"
    },
    {
      id: "proposal_ai", icon: <Send />, accent: "--product-proposal-ai",
      label: russian ? "Подготовить предложение" : "Prepare a proposal",
      description: russian
        ? "Составьте подробное предложение для клиента с описанием этапов, сроков и ожидаемого результата работы."
        : "Write a detailed proposal for your client with a description of the milestones, timeline and expected result.",
      preview: russian ? "Этапы работы и результат" : "Milestones and deliverables"
    }
  ] as const;
  const noop = () => {};
  const toggleLabel = russian ? "Показать пароль" : "Show password";
  const registration = (
    <div className="form-grid">
      <TextField label={auth.fields.emailLabel} type="email" value="example" onChange={noop}
        error={auth.validation.invalidEmail} />
      <PasswordField label={auth.fields.passwordLabel} value="example" toggleLabel={toggleLabel}
        onChange={noop} hint={auth.passwordLengthHint} />
      <PasswordField label={auth.fields.passwordConfirmLabel} value="example" toggleLabel={toggleLabel}
        onChange={noop} />
      <Button type="button">{auth.actions.createAccount}</Button>
      <Button type="button" variant={ButtonVariant.Secondary}>{russian ? "Отмена" : "Cancel"}</Button>
      <Button type="button" variant={ButtonVariant.Danger}>{russian ? "Удалить" : "Delete"}</Button>
      <Button type="button" loading>{russian ? "Отправка…" : "Sending…"}</Button>
    </div>
  );
  return renderToStaticMarkup(
    <section className="page-section form-grid">
      <h1 className="section-title">{messages[locale].Navigation.products}</h1>
      <div className="form-grid">
        <SearchField label={russian ? "Поиск" : "Search"} placeholder="" value={tasks[0].label}
          clearLabel={russian ? "Очистить поиск" : "Clear search"} onChange={noop} />
        <CategoryFilter label={russian ? "Категории" : "Categories"} value="all" onChange={noop}
          categories={[{ id: "all", label: russian ? "Все" : "All", count: tasks.length }, ...tasks]} />
        <TaskNavigation label={russian ? "Выберите задачу" : "Choose a task"} tasks={tasks} onSelect={noop} />
      </div>
      <ProductGrid>
        {tasks.map(({ id, icon, accent, label, description, preview }, index) => (
          <ProductCard key={id} id={id} icon={icon} accent={accent} title={label} description={description}
            previewLabel={russian ? "Пример результата" : "Example result"} preview={preview}
            highlighted={index === 0}
            usage={id === "proposal_ai" ? (russian ? "Осталось 2 из 3" : "2 of 3 remaining") : undefined}
            usageFraction={id === "proposal_ai" ? 2 / 3 : undefined}
            action={<a href={`/${locale}/products/${id}`} aria-label={`${open} · ${label}`}>{open}</a>} />
        ))}
      </ProductGrid>
      <div className="form-panel auth-page-panel">
        <SegmentedTabs label={auth.dialogTitle} value="register" onChange={noop} tabs={[
          { value: "login", label: auth.modes.login, panel: null },
          { value: "register", label: auth.modes.register, panel: registration }
        ]} />
      </div>
    </section>
  );
}
