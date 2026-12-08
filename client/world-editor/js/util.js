export {
  actionsToText,
  escapeHtml,
  numberOr,
  parseCsv,
  parseJson,
  parseLines,
  selectOptions,
  textToActions,
} from "../../shared/tool-ui.js";

export function uniqueId(existing, base) {
  let index = 1;
  while (existing.includes(`${base}-${index}`)) index += 1;
  return `${base}-${index}`;
}

export function cardLabel(catalog, cardId) {
  const entry = (catalog?.cards || []).find(card => card.id === cardId);
  return entry ? entry.label : cardId;
}
