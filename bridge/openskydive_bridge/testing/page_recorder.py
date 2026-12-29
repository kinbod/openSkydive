"""A passive page listener for ai steps, installed and read through the browser adapter's CDP channel.

The desktop agent drives the browser through the real GUI, so the engine cannot see which element it used.
The page itself can: the listener records every click, key and input the page received while an ai step ran,
with a stable selector, role and name for the element an event landed on. Typed text is never kept, only the
length of the field's value. The report shows these actions, and a passed step's only click becomes a locator
the person can keep in the case.

The same selector/role/name logic lists the page's interactive elements, which is what a heal suggestion is
chosen from when a deterministic step cannot find its target.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

# A stable selector for an element: a unique id/test-id/name/aria-label/placeholder attribute, else a short
# path of tags with nth-of-type. Shared by the recorder, the element list and the adapter's locators, so a click
# the engine dispatched and the same control in the element list carry the same selector.
_DESCRIBE = r"""
  const unique = (s) => document.querySelectorAll(s).length === 1;
  const describe = (el) => {
    for (const attr of ['data-testid', 'id', 'name', 'aria-label', 'placeholder']) {
      const value = el.getAttribute(attr);
      if (!value) continue;
      const s = attr === 'id' ? '#' + CSS.escape(value) : '[' + attr + '="' + value.replace(/"/g, '\\"') + '"]';
      if (unique(s)) return s;
    }
    const parts = [];
    let node = el;
    for (let d = 0; node && node.nodeType === 1 && d < 6; d += 1, node = node.parentElement) {
      let part = node.tagName.toLowerCase();
      if (node.id) { parts.unshift('#' + CSS.escape(node.id)); break; }
      const parent = node.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
    }
    return parts.join(' > ');
  };
"""

# An ARIA role and an accessible name, on top of the selector.
_HELPERS = (
    _DESCRIBE
    + "\n  const ROLES = {A: 'link', BUTTON: 'button', SELECT: 'combobox', TEXTAREA: 'textbox', IMG: 'img', SUMMARY: 'button'};"
    + "\n  const INPUT_ROLES = {button: 'button', checkbox: 'checkbox', radio: 'radio', submit: 'button', reset: 'button',"
    + "\n                       range: 'slider', number: 'spinbutton'};"
    + "\n  const role = (el) => {"
    + "\n    const explicit = el.getAttribute('role');"
    + "\n    if (explicit) return explicit;"
    + "\n    if (el.tagName === 'INPUT') return INPUT_ROLES[el.type] || 'textbox';"
    + "\n    return ROLES[el.tagName] || null;"
    + "\n  };"
    + "\n  const name = (el) => {"
    + "\n    const label = el.getAttribute('aria-label') || el.getAttribute('title')"
    + "\n      || (el.labels && el.labels[0] ? el.labels[0].textContent.trim() : '');"
    + "\n    if (label) return label;"
    + "\n    const text = (el.textContent || '').trim();"
    + "\n    return text.length > 80 ? text.slice(0, 80) : text;"
    + "\n  };"
    + "\n  const where = (el) => ({selector: describe(el), tag: el.tagName.toLowerCase(), role: role(el), name: name(el)});"
)

# For the adapter's locator scripts, which return the element they found: the same selector the element list uses.
DESCRIBE = _DESCRIBE

INSTALL = (
    "(() => {"
    + "\n  const KEY = '__openskydiveRecords';"
    + "\n  if (window.__openskydiveRecorder) {"
    + "\n    window.__openskydiveRecorder.length = 0;"
    + "\n    try { sessionStorage.removeItem(KEY); } catch (e) {}"
    + "\n    return 'reset';"
    + "\n  }"
    + "\n  // A page that navigates or reloads mid-step loses its listeners and its window: what the earlier"
    + "\n  // document saw is only kept if the new one takes it over, so this adopts it instead of starting empty."
    + "\n  let records = [];"
    + "\n  try { records = JSON.parse(sessionStorage.getItem(KEY) || '[]') || []; } catch (e) { records = []; }"
    + "\n  const keep = () => { try { sessionStorage.setItem(KEY, JSON.stringify(records)); } catch (e) {} };"
    + "\n  const push = (record) => { records.push(record); keep(); };"
    + _HELPERS
    + "\n  const element = (e) => (e.target instanceof Element ? e.target : null);"
    + "\n  document.addEventListener('click', (e) => {"
    + "\n    const el = element(e);"
    + "\n    if (el) push({kind: 'click', ...where(el), url: location.href});"
    + "\n  }, true);"
    + "\n  document.addEventListener('input', (e) => {"
    + "\n    const el = element(e);"
    + "\n    if (el && typeof el.value === 'string') push({kind: 'type', ...where(el), valueLength: String(el.value.length), url: location.href});"
    + "\n  }, true);"
    + "\n  document.addEventListener('keydown', (e) => {"
    + "\n    if (e.key.length !== 1) push({kind: 'press', key: e.key, url: location.href});"
    + "\n  }, true);"
    + "\n  window.__openskydiveRecorder = records;"
    + "\n  keep();"
    + "\n  return 'installed';"
    + "\n})()"
)

TAKE = r"""
(() => {
  const KEY = '__openskydiveRecords';
  let stored = [];
  try { stored = JSON.parse(sessionStorage.getItem(KEY) || '[]') || []; } catch (e) { stored = []; }
  // The in-memory list is the fast path, but a page can hold records the current document's list never saw:
  // a same-origin frame, or a document that arrived between the write and this read. Reading only the list
  // reported an empty step while the page still had the actions, so whichever holds more is the page's answer.
  const live = Array.isArray(window.__openskydiveRecorder) ? window.__openskydiveRecorder : [];
  const taken = (live.length >= stored.length ? live : stored).slice();
  live.length = 0;
  try { sessionStorage.removeItem(KEY); } catch (e) {}
  return JSON.stringify(taken);
})()
"""

# Every element a person could operate, with the same selector/role/name the recorder gives a click.
LIST = (
    "(() => { /* __openskydiveListInteractive */"
    + _HELPERS
    + "\n  const interactive = 'a, button, input, select, textarea, summary, [role], [tabindex], [onclick]';"
    + "\n  const seen = new Set();"
    + "\n  const out = [];"
    + "\n  for (const el of document.querySelectorAll(interactive)) {"
    + "\n    if (out.length >= 200) break;"
    + "\n    const rect = el.getBoundingClientRect();"
    + "\n    if (rect.width === 0 || rect.height === 0 || el.disabled) continue;"
    + "\n    const item = where(el);"
    + "\n    if (!item.selector || seen.has(item.selector)) continue;"
    + "\n    seen.add(item.selector);"
    + "\n    out.push(item);"
    + "\n  }"
    + "\n  return JSON.stringify(out);"
    + "\n})()"
)


def merge(records: Any) -> list[dict[str, Any]]:
    """Keep well-formed records; typing into one element several times in a row is one action with the final length."""
    merged: list[dict[str, Any]] = []
    for item in records if isinstance(records, list) else []:
        if not isinstance(item, Mapping):
            continue
        record = dict(item)
        if record.get("kind") == "type":
            try:
                length = int(record.get("valueLength") or 0)
            except (TypeError, ValueError):
                length = 0
            previous = merged[-1] if merged else None
            if previous is not None and previous.get("kind") == "type" and previous.get("selector") == record.get("selector"):
                previous["valueLength"] = length
                continue
            record["valueLength"] = length
        merged.append(record)
    return merged


def parse(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return merge(raw)


def parse_elements(raw: Any) -> list[dict[str, Any]]:
    """Interactive elements as the adapter got them; anything without a selector is dropped."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return [dict(item) for item in raw if isinstance(item, Mapping) and item.get("selector")] if isinstance(raw, list) else []
