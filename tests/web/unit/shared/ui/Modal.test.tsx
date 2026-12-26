import { StrictMode, useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Button } from "@/shared/ui/Button";
import { Modal } from "@/shared/ui/Modal";

function Harness() {
  const [open, setOpen] = useState(false);

  return (
    <>
      <Button onClick={() => setOpen(true)}>Открыть</Button>
      <Modal
        open={open}
        title="Подтверждение"
        description="Проверьте решение"
        onClose={() => setOpen(false)}
        footer={<Button>Подтвердить</Button>}
      >
        Содержимое окна
      </Modal>
    </>
  );
}

describe("Modal", () => {
  it('skips hidden steps and closed details while trapping focus',async()=>{
    const user=userEvent.setup();
    render(<Modal open title="Этапы" onClose={()=>{}}><button>Последнее видимое действие</button><div hidden inert><button>Скрытый этап</button></div><details><summary>Дополнительно</summary><button>Закрытая форма</button></details></Modal>);
    const dialog=screen.getByRole('dialog',{name:'Этапы'});
    within(dialog).getByText('Дополнительно').focus();
    await user.tab();
    expect(within(dialog).getByRole('button',{name:'Закрыть окно'})).toHaveFocus();
  });

  it('handles Escape only in the most recently opened dialog',()=>{
    const outer=vi.fn(),inner=vi.fn();
    function Nested(){const [open,setOpen]=useState(false);return <Modal open title="Внешнее" onClose={outer}><button onClick={()=>setOpen(true)}>Открыть вложенное</button><Modal open={open} title="Вложенное" onClose={inner}>Подтверждение</Modal></Modal>;}
    render(<Nested/>);fireEvent.click(screen.getByRole('button',{name:'Открыть вложенное'}));
    fireEvent.keyDown(document,{key:'Escape'});
    expect(inner).toHaveBeenCalledOnce();expect(outer).not.toHaveBeenCalled();
  });
  it("traps focus, closes on Escape and restores focus", async () => {
    const user = userEvent.setup();
    const previousOverflow=document.body.style.overflow;
    render(<Harness />);

    const trigger = screen.getByRole("button", { name: "Открыть" });
    await user.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Подтверждение" });
    expect(document.body.style.overflow).toBe("hidden");
    expect(dialog).toContainElement(document.activeElement as HTMLElement);

    await user.tab({ shift: true });
    expect(
      screen.getByRole("button", { name: "Подтвердить" }),
    ).toHaveFocus();

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(trigger).toHaveFocus();
    expect(document.body.style.overflow).toBe(previousOverflow);
  });

  it("does not render a closed dialog", () => {
    render(
      <Modal open={false} title="Закрыто" onClose={() => undefined}>
        Содержимое
      </Modal>,
    );

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps focus in a replacement dialog and returns to the original opener when it closes", async () => {
    function Handoff() {
      const [step, setStep] = useState(0);
      return <>
        <Button onClick={() => setStep(1)}>Начать проверку</Button>
        <Modal open={step === 1} title="Первое окно" onClose={() => setStep(0)}>
          <Button onClick={() => setStep(2)}>Следующее окно</Button>
        </Modal>
        <Modal open={step === 2} title="Второе окно" onClose={() => setStep(0)}>
          Подтверждение второго шага
        </Modal>
      </>;
    }
    const user = userEvent.setup();
    render(<Handoff />);
    const trigger = screen.getByRole("button", { name: "Начать проверку" });
    await user.click(trigger);
    await user.click(screen.getByRole("button", { name: "Следующее окно" }));
    const replacement = screen.getByRole("dialog", { name: "Второе окно" });
    await waitFor(() => expect(replacement).toContainElement(document.activeElement as HTMLElement));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("restores the opener after StrictMode replays an initially open dialog's effects", async () => {
    function Conditional() {
      const [open, setOpen] = useState(false);
      return <>
        <Button onClick={() => setOpen(true)}>Открыть проверку StrictMode</Button>
        {open && <Modal open title="Проверка StrictMode" onClose={() => setOpen(false)}>Данные проверки</Modal>}
      </>;
    }
    const user = userEvent.setup();
    render(<StrictMode><Conditional /></StrictMode>);
    const trigger = screen.getByRole("button", { name: "Открыть проверку StrictMode" });
    await user.click(trigger);
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(trigger).toHaveFocus());
  });

  it("preserves the real nested trigger when StrictMode replays both dialogs", async () => {
    function Nested() {
      const [outer, setOuter] = useState(false);
      const [inner, setInner] = useState(false);
      return <>
        <Button onClick={() => setOuter(true)}>Открыть внешний шаг</Button>
        {outer && <Modal open title="Внешний шаг" onClose={() => setOuter(false)}>
          <Button onClick={() => setInner(true)}>Открыть внутренний шаг</Button>
          {inner && <Modal open title="Внутренний шаг" onClose={() => setInner(false)}>Вложенная проверка</Modal>}
        </Modal>}
      </>;
    }
    const user = userEvent.setup();
    render(<StrictMode><Nested /></StrictMode>);
    const outerTrigger = screen.getByRole("button", { name: "Открыть внешний шаг" });
    await user.click(outerTrigger);
    const innerTrigger = screen.getByRole("button", { name: "Открыть внутренний шаг" });
    await user.click(innerTrigger);
    expect(screen.getByRole("dialog", { name: "Внутренний шаг" })).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Внутренний шаг" })).not.toBeInTheDocument());
    await waitFor(() => expect(innerTrigger).toHaveFocus());
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(outerTrigger).toHaveFocus());
  });
});
