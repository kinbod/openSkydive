"""A passive page listener for ai steps, installed and read through the browser adapter's CDP channel.

The desktop agent drives the browser through the real GUI, so the engine cannot see which element it used.
The page itself can: the listener records every click, key and input the page received while an ai step ran,
with a stable selector, role and name for the element an event landed on. Typed text is never kept, only the
length of the field's value. The report shows these actions, and a passed step's first click becomes a locator
the person can keep in the case.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

INSTALL = r"""
(() => {
  const KEY = '__openskydiveRecords';
  if (window.__openskydiveRecorder) {
    window.__openskydiveRecorder.length = 0;
    try { sessionStorage.removeItem(KEY); } catch (e) {}
    return 'reset';
  }
  const records = [];
  // Kept in sessionStorage too, so a click that navigates away is still recorded when the next document is asked.
  const keep = () => { try { sessionStorage.setItem(KEY, JSON.stringify(records)); } catch (e) {} };
  const push = (record) => { records.push(record); keep(); };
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
  const ROLES = {A: 'link', BUTTON: 'button', SELECT: 'combobox', TEXTAREA: 'textbox', IMG: 'img', SUMMARY: 'button'};
  const INPUT_ROLES = {button: 'button', checkbox: 'checkbox', radio: 'radio', submit: 'button', reset: 'button',
                       range: 'slider', number: 'spinbutton'};
  const role = (el) => {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    if (el.tagName === 'INPUT') return INPUT_ROLES[el.type] || 'textbox';
    return ROLES[el.tagName] || null;
  };
  const name = (el) => {
    const label = el.getAttribute('aria-label') || el.getAttribute('title')
      || (el.labels && el.labels[0] ? el.labels[0].textContent.trim() : '');
    if (label) return label;
    const text = (el.textContent || '').trim();
    return text.length > 80 ? text.slice(0, 80) : text;
  };
  const element = (e) => (e.target instanceof Element ? e.target : null);
  const where = (el) => ({selector: describe(el), tag: el.tagName.toLowerCase(), role: role(el), name: name(el)});
  document.addEventListener('click', (e) => {
    const el = element(e);
    if (el) push({kind: 'click', ...where(el)});
  }, true);
  document.addEventListener('input', (e) => {
    const el = element(e);
    if (el && typeof el.value === 'string') push({kind: 'type', ...where(el), valueLength: String(el.value.length)});
  }, true);
  document.addEventListener('keydown', (e) => {
    if (e.key.length !== 1) push({kind: 'press', key: e.key});
  }, true);
  window.__openskydiveRecorder = records;
  try { sessionStorage.removeItem(KEY); } catch (e) {}
  return 'installed';
})()
"""

TAKE = r"""
(() => {
  const KEY = '__openskydiveRecords';
  let records = window.__openskydiveRecorder;
  if (!records) {
    try { records = JSON.parse(sessionStorage.getItem(KEY) || '[]'); } catch (e) { records = []; }
  }
  const taken = records.slice();
  records.length = 0;
  try { sessionStorage.removeItem(KEY); } catch (e) {}
  return JSON.stringify(taken);
})()
"""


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
