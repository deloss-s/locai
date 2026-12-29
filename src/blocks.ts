/**
 * Cuts an answer into pieces that can be drawn on their own. While it is being written only the last piece
 * changes, so the rest does not have to be parsed again. A cut is made only at a blank line where Markdown
 * surely starts something new.
 */
export function blocks(text: string): string[] {
  // A link defined elsewhere in the text needs the whole of it.
  if (/^ {0,3}\[[^\]]+\]:/m.test(text)) return [text];
  const done: string[] = [];
  let piece: string[] = [];
  let fence = "";
  let blank = false;
  let list = false;
  for (const line of text.split("\n")) {
    if (!fence && !line.trim()) {
      blank = piece.length > 0;
      piece.push(line);
      continue;
    }
    const item = /^ {0,3}([-*+]|\d+[.)])\s/.test(line);
    if (!fence && blank && !/^\s/.test(line) && !(list && item)) {
      done.push(piece.join("\n"));
      piece = [];
    }
    if (piece.every((l) => !l.trim())) list = false;
    list ||= item;
    blank = false;
    const mark = /^\s*(`{3,}(?=[^`]*$)|~{3,})(.*)$/.exec(line);
    if (mark && !fence) fence = mark[1];
    else if (mark && mark[1][0] === fence[0] && mark[1].length >= fence.length && !mark[2].trim()) fence = "";
    piece.push(line);
  }
  if (piece.some((l) => l.trim())) done.push(piece.join("\n"));
  return done;
}
