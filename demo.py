import html as html_module
import logging

# Логирование в терминал
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

import gradio as gr

from recipe_handler import VALID_FORMATS, handle_recipe_api

# --- Валидация ---
MAX_INPUT_LENGTH = 500
MIN_INPUT_LENGTH = 5

# Whitelist коротких блюд: проходят проверку min 5 как явное исключение.
# Сравнение после trim + lower + схлопывания пробелов.
SHORT_DISH_WHITELIST = {"щи", "хе"}

# --- Локальные данные для подсказок (без API) ---
SHORT_DISHES = ["Щи", "Хе"]
POPULAR_DISHES = ["Борщ", "Цезарь", "Пицца", "Карбонара", "Торт"]

FOOD_CATEGORIES = {
    "суп": [
        "борщ",
        "щи",
        "солянка",
        "укха",
        "рассольник",
        "харчо",
        "куриный бульон",
        "грибной суп",
    ],
    "салат": [
        "цезарь",
        "оливье",
        "виктория",
        "греческий",
        "винегрет",
        "крабовый",
        "цезарь с курицей",
    ],
    "бутерброд": [
        "с сыром",
        "с колбасой",
        "с авокадо",
        "с лососем",
        "с икрой",
        "с грибами",
    ],
    "выпечка": ["пицца", "пирог", "булочка", "пирожки", "штрудель", "брецель"],
    "мясо": ["курица", "говядина", "свинина", "фарш", "стейк", "котлеты"],
    "паста": ["карбонара", "болоньезе", "каббоне", "альфредо", "пенне"],
    "десерт": ["торт", "печенье", "мороженое", "пудинг", "чизкейк", "макаронс"],
    "закуски": ["наггетсы", "крылышки", "кольца лука", "картофель фри"],
}


# ---------------------------------------------------------------------------
# Нормализация и валидация
# ---------------------------------------------------------------------------


def _normalize(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


def _is_short_whitelisted(value: str) -> bool:
    return _normalize(value) in SHORT_DISH_WHITELIST


def validate_dish_input(value) -> dict:
    """Возвращает состояние валидации.

    type: empty | short | long | ok
    """
    raw = "" if value is None else str(value)
    stripped = raw.strip()

    if not stripped:
        return {"ok": False, "type": "empty", "message": "Введите название блюда"}

    if len(stripped) > MAX_INPUT_LENGTH:
        return {
            "ok": False,
            "type": "long",
            "message": f"Слишком длинный запрос: максимум {MAX_INPUT_LENGTH} символов",
        }

    # Whitelist проверяем до min 5 — это и есть исключение
    if _is_short_whitelisted(stripped):
        return {"ok": True, "type": "ok", "value": stripped}

    if len(stripped) < MIN_INPUT_LENGTH:
        remaining = MIN_INPUT_LENGTH - len(stripped)
        return {
            "ok": False,
            "type": "short",
            "remaining": remaining,
            "message": (
                f"Введите ещё {remaining} символ(а/ов) "
                f"или выберите блюдо из подсказок: Щи, Хе"
            ),
        }

    # Запрет: ввод без букв (только цифры, пробелы, спецсимволы)
    if not any(ch.isalpha() for ch in stripped):
        return {
            "ok": False,
            "type": "no_letters",
            "message": "Введите название блюда (должно содержать хотя бы одну букву)",
        }

    return {"ok": True, "type": "ok", "value": stripped}


# ---------------------------------------------------------------------------
# HTML-подсказки (кликабельные чипы)
# ---------------------------------------------------------------------------


def _chip_html(label: str, value: str | None = None) -> str:
    val = value if value is not None else label
    return (
        f'<button type="button" class="dish-chip" '
        f'data-dish="{html_module.escape(val, quote=True)}">'
        f"{html_module.escape(label)}</button>"
    )


def _build_suggestions_html(dish_text: str) -> str:
    """Строит HTML с чипами: короткие блюда, популярное, категории.

    Если по введённому символу есть совпадения — фильтрует. Иначе — дефолт.
    """
    q = _normalize(dish_text)
    short = list(SHORT_DISHES)
    popular = list(POPULAR_DISHES)
    categories = {k: list(v) for k, v in FOOD_CATEGORIES.items()}

    if q:
        short_f = [d for d in short if q in _normalize(d)]
        popular_f = [d for d in popular if q in _normalize(d)]
        cat_f: dict[str, list[str]] = {}
        for cat, dishes in categories.items():
            dish_matches = [d for d in dishes if q in _normalize(d)]
            if q in _normalize(cat) or dish_matches:
                cat_f[cat] = dish_matches if dish_matches else dishes[:3]
        if short_f or popular_f or cat_f:
            short, popular, categories = short_f, popular_f, cat_f
        # если совпадений нет — оставляем дефолтный набор (фолбэк)

    parts: list[str] = []

    if short:
        parts.append(
            '<div class="sugg-section">'
            '<div class="sugg-title">Короткие блюда</div>'
            '<div class="chips">' + "".join(_chip_html(d) for d in short) + "</div>"
            "</div>"
        )

    if popular:
        parts.append(
            '<div class="sugg-section">'
            '<div class="sugg-title">Популярное</div>'
            '<div class="chips">' + "".join(_chip_html(d) for d in popular) + "</div>"
            "</div>"
        )

    if categories:
        cat_html = []
        for cat, dishes in categories.items():
            cat_html.append(
                '<div class="sugg-cat">'
                f'<span class="sugg-cat-name">{html_module.escape(cat)}</span>'
                + "".join(_chip_html(d) for d in dishes[:4])
                + "</div>"
            )
        parts.append(
            '<div class="sugg-section">'
            '<div class="sugg-title">Категории</div>' + "".join(cat_html) + "</div>"
        )

    return "".join(parts)


def _plain_suggestions(dish_text: str) -> str:
    """Текстовая версия подсказок для Textbox результата."""
    q = _normalize(dish_text)
    lines = ["💡 Подсказки:"]

    short = [d for d in SHORT_DISHES if not q or q in _normalize(d)]
    if short:
        lines.append("➡️ Короткие блюда: " + ", ".join(short))

    popular = [d for d in POPULAR_DISHES if not q or q in _normalize(d)]
    if popular:
        lines.append("➡️ Популярное: " + ", ".join(popular))

    if not short and not popular:
        lines.append("➡️ Популярное: " + ", ".join(POPULAR_DISHES))

    lines.append("➡️ Категории: " + ", ".join(FOOD_CATEGORIES.keys()))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Обработчики UI
# ---------------------------------------------------------------------------


def generate_shopping_list(dish, people, _tone, output_format):
    """Валидация + вызов API только при успешной проверке."""
    state = validate_dish_input(dish)

    if not state["ok"]:
        if state["type"] == "short":
            return f"⚠️ {state['message']}\n\n{_plain_suggestions(dish or '')}"
        if state["type"] == "no_letters":
            return f"⚠️ {state['message']}"
        return f"⚠️ {state['message']}"

    try:
        return handle_recipe_api(state["value"], people, output_format)
    except Exception as exc:  # noqa: BLE001
        # Любая непредвиденная ошибка → пользователю, а не traceback
        return f"⚠️ Не удалось сгенерировать рецепт: {exc}"


def update_char_count(dish_text):
    """Счётчик показываем только после 450 символов."""
    if dish_text is None:
        dish_text = ""
    count = len(dish_text)
    if count < 450:
        return ""
    if count <= MAX_INPUT_LENGTH:
        return (
            '<div style="padding:10px;border-radius:8px;background:#f0fdf4;border:1px solid #bbf7d0;">'
            f'<span style="font-weight:bold;color:#16a34a;">Символов: {count} / {MAX_INPUT_LENGTH}</span><br>'
            '<span style="color:#27ae60;">✅ OK</span>'
            "</div>"
        )
    return (
        '<div style="padding:10px;border-radius:8px;background:#fdf2f2;border:1px solid #f5c6c6;">'
        f'<span style="font-weight:bold;color:#c0392b;">Символов: {count} / {MAX_INPUT_LENGTH}</span><br>'
        '<span style="color:#e74c3c;">⚠️ Превышен максимум!</span>'
        "</div>"
    )


def update_suggestion_box(dish_text):
    state = validate_dish_input(dish_text)

    if state["type"] == "empty":
        return '<div class="info-box">💡 Введите название блюда для подсказок...</div>'

    if state["ok"]:
        return '<div class="ok-box">✅ Можно генерировать список покупок</div>'

    if state["type"] == "long":
        return f'<div class="err-box">⚠️ {html_module.escape(state["message"])}</div>'

    if state["type"] == "no_letters":
        return f'<div class="err-box">⚠️ {html_module.escape(state["message"])}</div>'

    # short
    chips = _build_suggestions_html(dish_text or "")
    header = html_module.escape(state["message"])
    return (
        f'<div class="sugg-box"><div class="sugg-header">💡 {header}</div>{chips}</div>'
    )


# ---------------------------------------------------------------------------
# JS + CSS (инжектятся в <head> через gr.Blocks(head=...))
# ---------------------------------------------------------------------------

HEAD = """
<style>
  .sugg-box { padding:12px; border-radius:8px; background:#fff8e1; border:1px solid #ffe082; }
  .sugg-header { font-weight:700; color:#f57f17; margin-bottom:10px; }
  .sugg-section { margin-top:10px; }
  .sugg-title { font-weight:600; color:#92400e; margin-bottom:6px; font-size:14px; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; }
  .dish-chip {
    display:inline-block; padding:6px 12px; border-radius:999px;
    border:1px solid #f59e0b; background:#ffffff; color:#92400e;
    font-size:14px; cursor:pointer; transition:background .15s, transform .05s;
  }
  .dish-chip:hover { background:#fde68a; }
  .dish-chip:active { transform:scale(0.97); }
  .sugg-cat { margin-bottom:8px; }
  .sugg-cat-name { font-weight:600; color:#78350f; margin-right:8px; font-size:13px; text-transform:capitalize; }
  .info-box { padding:10px; border-radius:8px; background:#f8f9fa; border:1px dashed #dee2e6; color:#6c757d; }
  .ok-box { padding:10px; border-radius:8px; background:#f0fdf4; border:1px solid #bbf7d0; color:#16a34a; }
  .err-box { padding:10px; border-radius:8px; background:#fdf2f2; border:1px solid #f5c6c6; color:#c0392b; }
</style>
<script>
(function () {
  function getTa() {
    var wrap = document.getElementById('dish-input');
    return wrap ? wrap.querySelector('textarea') : null;
  }
  function norm(v) {
    return (v || '').trim().toLowerCase().replace(/\\s+/g, ' ');
  }
  function isValid(v) {
    var n = norm(v);
    if (!n) return false;
    if (n === 'щи' || n === 'хе') return true;
    var raw = (v || '').trim();
    return raw.length >= 5 && raw.length <= 500;
  }
  function setValue(value) {
    var ta = getTa();
    if (!ta) return;
    var setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
    setter.call(ta, value);
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    ta.focus();
  }
  window.__dishSetValue = setValue;

  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!(t instanceof Element)) return;
    var chip = t.closest('[data-dish]');
    if (!chip) return;
    e.preventDefault();
    setValue(chip.getAttribute('data-dish'));
  }, true);

  var activeIdx = -1;
  function chips() {
    return Array.prototype.slice.call(document.querySelectorAll('[data-dish]'));
  }
  function highlight(list, idx) {
    list.forEach(function (c, i) {
      if (i === idx) {
        c.style.outline = '2px solid #f59e0b';
        c.style.background = '#fef3c7';
      } else {
        c.style.outline = 'none';
        c.style.background = '';
      }
    });
  }

  document.addEventListener('keydown', function (e) {
    var ta = getTa();
    if (!ta || e.target !== ta) return;
    var list = chips();

    if (e.key === 'Escape') {
      activeIdx = -1;
      var box = document.querySelector('.sugg-box');
      if (box) box.style.display = 'none';
      return;
    }

    if (!list.length) return;

    if (e.key === 'ArrowDown') {
      e.preventDefault();
      activeIdx = (activeIdx + 1) % list.length;
      highlight(list, activeIdx);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      activeIdx = (activeIdx - 1 + list.length) % list.length;
      highlight(list, activeIdx);
    } else if (e.key === 'Enter') {
      if (activeIdx >= 0 && list[activeIdx]) {
        e.preventDefault();
        setValue(list[activeIdx].getAttribute('data-dish'));
        activeIdx = -1;
        highlight(list, -1);
        return;
      }
      if (!isValid(ta.value) && list[0]) {
        e.preventDefault();
        setValue(list[0].getAttribute('data-dish'));
        return;
      }
      if (isValid(ta.value)) {
        var btns = Array.prototype.slice.call(document.querySelectorAll('button'));
        var submit = btns.find(function (b) {
          return (b.textContent || '').indexOf('Сгенерировать') !== -1;
        });
        if (submit) {
          e.preventDefault();
          submit.click();
        }
      }
    }
  }, true);

  document.addEventListener('input', function (e) {
    var ta = getTa();
    if (ta && e.target === ta) {
      activeIdx = -1;
      var box = document.querySelector('.sugg-box');
      if (box) box.style.display = '';
    }
  }, true);
})();
</script>
"""


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------


def build_ui():
    with gr.Blocks(head=HEAD) as demo:
        gr.Markdown("# 🍳 Генератор списка покупок")
        gr.Markdown(
            "Введите название блюда, выберите количество порций и формат ответа. "
            "Минимум **5 символов** (для «Щи» и «Хе» действует исключение)."
        )

        with gr.Row():
            with gr.Column(scale=3):
                dish_input = gr.Textbox(
                    label="Что приготовить",
                    placeholder="Например: блинчики, паста карбонара, салат цезарь",
                    lines=3,
                    max_lines=10,
                    elem_id="dish-input",
                )
                char_count = gr.HTML(value="")
                suggestion_box = gr.HTML(
                    value='<div class="info-box">💡 Введите название блюда для подсказок...</div>'
                )
            with gr.Column(scale=2):
                people_input = gr.Dropdown(
                    choices=["1", "2", "4", "6"],
                    value="2",
                    label="На сколько человек",
                )
                tone_input = gr.Dropdown(
                    choices=["Дружелюбный", "Официальный"],
                    value="Дружелюбный",
                    label="Тон ответа (не используется)",
                )
                format_input = gr.Dropdown(
                    choices=VALID_FORMATS,
                    value="Список продуктов",
                    label="Формат вывода",
                )

        submit_btn = gr.Button("Сгенерировать список покупок", variant="primary")
        result_output = gr.Textbox(label="Результат", lines=12, max_lines=30)

        # .input — срабатывает сразу, в т.ч. при вставке длинного текста
        dish_input.input(fn=update_char_count, inputs=dish_input, outputs=char_count)
        dish_input.input(
            fn=update_suggestion_box, inputs=dish_input, outputs=suggestion_box
        )

        inputs = [dish_input, people_input, tone_input, format_input]
        submit_btn.click(
            fn=generate_shopping_list, inputs=inputs, outputs=result_output
        )

        gr.Examples(
            examples=[
                ["Блинчики", "2", "Дружелюбный", "Список продуктов"],
                ["Паста карбонара", "4", "Официальный", "Список + шаги"],
                ["Салат Цезарь", "1", "Дружелюбный", "Список продуктов"],
            ],
            inputs=inputs,
            outputs=result_output,
        )

    return demo


if __name__ == "__main__":
    demo = build_ui()
    demo.launch()
