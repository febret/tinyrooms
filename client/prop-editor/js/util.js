export {
  actionsToText,
  checkbox,
  escapeHtml,
  field,
  numberInput,
  numberOr,
  panelHeader,
  parseCsv,
  parseLines,
  selectOptions,
  setPath,
  textarea,
  textInput,
  textToActions,
} from "../../shared/tool-ui.js";

/** True when the file-level CONFIG differs from its saved snapshot. Only `scale_adjust` is editable. */
export function configScaleDirty(file, fileSnapshot) {
  if (!file || !fileSnapshot) return false;
  return file.scale_adjust !== fileSnapshot.scale_adjust;
}

export function clone(value) {
  return structuredClone(value);
}
