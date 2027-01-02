type KeyEvent = { keyCode: number; nativeEvent: { isComposing: boolean } };

/**
 * True for keys an input method uses while it turns keystrokes into Japanese,
 * Chinese or Korean text, such as the Enter that confirms a word. Safari ends
 * the composition before it reports that Enter, so only keyCode 229 marks it.
 */
export function isComposingKey(event: KeyEvent): boolean {
  return event.nativeEvent.isComposing || event.keyCode === 229;
}
