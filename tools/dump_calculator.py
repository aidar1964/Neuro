"""Дамп UIA-элементов окна «Калькулятор» (только релевантные).
Запусти ДВАЖДЫ:
  1) режим «Инженерный», флайаут тригонометрии ЗАКРЫТ;
  2) флайаут ОТКРЫТ (кликнуть «Тригонометрия» руками).

Цель: подтвердить automation_id липких модификаторов (2nd/hyp),
кнопки единиц угла (RAD) и их ToggleState для гвардий сценария.
"""
from neuro.body.uia_locator import _engine

KEYS = ("нженер", "обычн", "научн", "standard", "scientific",
        "trig", "cos", "pane", "nav", "hyp", "град", "радиан",
        "degrees", "radians", "f-e", "shift")


def main() -> None:
    uia, mod = _engine()
    root = uia.GetRootElement()
    win = root.FindFirst(
        mod.TreeScope_Children,
        uia.CreatePropertyCondition(mod.UIA_NamePropertyId, "Калькулятор"))
    if win is None:
        print("Окно 'Калькулятор' не найдено")
        return
    elems = win.FindAll(mod.TreeScope_Descendants, uia.CreateTrueCondition())
    shown = 0
    for i in range(elems.Length):
        try:
            el = elems.GetElement(i)
            aid = el.CurrentAutomationId or ""
            name = el.CurrentName or ""
        except Exception:
            continue
        blob = f"{aid} {name}".lower()
        if any(k in blob for k in KEYS):
            r = el.CurrentBoundingRectangle
            off = int(getattr(el, "CurrentIsOffscreen", 0))
            # ToggleState, если паттерн есть (для 2nd/hyp/RAD).
            toggle = ""
            try:
                raw = el.GetCurrentPattern(mod.UIA_TogglePatternId)
                if raw is not None:
                    st = int(raw.QueryInterface(
                        mod.IUIAutomationTogglePattern).CurrentToggleState)
                    toggle = f" toggle={st}"
            except Exception:
                pass
            print(f"aid={aid!r:26} name={name!r:42} off={off}"
                  f"{toggle} rect=({r.left},{r.top})-({r.right},{r.bottom})")
            shown += 1
    print(f"--- всего элементов: {elems.Length}, подходящих: {shown}")


if __name__ == "__main__":
    main()