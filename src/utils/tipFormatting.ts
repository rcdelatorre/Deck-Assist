export type TipBlock =
  | { kind: "paragraph"; text: string }
  | { kind: "step"; marker: string; text: string }
  | { kind: "bullet"; text: string };

const NUMBERED_PREFIX_NOUN_RE =
  /\b(?:act|area|boss|chapter|day|floor|level|part|patch|phase|quest|round|section|stage|step|tier|turn|version|wave|world)\s*$/i;

const INLINE_STEP_TOKEN_RE = /(?:^|\s)(\d{1,2})([.)])\s+(?=\S)/g;
const INLINE_BULLET_SPLIT_RE = /\s+(?=•\s+\S)/;
const LINE_STEP_RE = /^(\d{1,2}[.)])\s+(.+)$/;
const LINE_BULLET_RE = /^(?:•|-|\*)\s+(.+)$/;

function isValidAnchorBoundary(line: string, tokenStart: number, isStartOfSequence: boolean): boolean {
  if (tokenStart === 0) return true;
  const before = line.slice(0, tokenStart);
  if (NUMBERED_PREFIX_NOUN_RE.test(before)) return false;
  if (isStartOfSequence) {
    return /[:.!?;—–\-)\]]\s*$/.test(before) || /\s+$/.test(before);
  }
  return /\s+$/.test(before);
}

function splitInlineNumberedSteps(line: string): string[] {
  const candidates: Array<{ tokenStart: number; num: number; delim: string }> = [];
  INLINE_STEP_TOKEN_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = INLINE_STEP_TOKEN_RE.exec(line)) !== null) {
    const leadingOffset = match[0].startsWith(match[1]) ? 0 : 1;
    const tokenStart = match.index + leadingOffset;
    const num = Number(match[1]);
    if (num >= 1 && num <= 15) {
      candidates.push({ tokenStart, num, delim: match[2] });
    }
  }
  if (candidates.length < 2) return [line];

  for (let startIdx = 0; startIdx < candidates.length; startIdx += 1) {
    const first = candidates[startIdx];
    if (first.num !== 1 || !isValidAnchorBoundary(line, first.tokenStart, true)) {
      continue;
    }
    const anchors = [first];
    let expected = 2;
    for (let i = startIdx + 1; i < candidates.length; i += 1) {
      const cand = candidates[i];
      if (cand.delim !== first.delim) continue;
      if (cand.num === expected && isValidAnchorBoundary(line, cand.tokenStart, false)) {
        anchors.push(cand);
        expected += 1;
      }
    }
    if (anchors.length >= 2) {
      const segments: string[] = [];
      const prefix = line.slice(0, anchors[0].tokenStart).trim();
      if (prefix) segments.push(prefix);
      for (let i = 0; i < anchors.length; i += 1) {
        const end = i + 1 < anchors.length ? anchors[i + 1].tokenStart : line.length;
        const part = line.slice(anchors[i].tokenStart, end).trim();
        if (part) segments.push(part);
      }
      return segments;
    }
  }

  return [line];
}

function splitInlineBullets(line: string): string[] {
  if (!line.includes("•")) return [line];
  const parts = line.split(INLINE_BULLET_SPLIT_RE).map((part) => part.trim()).filter(Boolean);
  return parts.length > 1 ? parts : [line];
}

function parseLineToBlock(line: string): TipBlock {
  const stepMatch = LINE_STEP_RE.exec(line);
  if (stepMatch) {
    return { kind: "step", marker: stepMatch[1], text: stepMatch[2].trim() };
  }
  const bulletMatch = LINE_BULLET_RE.exec(line);
  if (bulletMatch) {
    return { kind: "bullet", text: bulletMatch[1].trim() };
  }
  return { kind: "paragraph", text: line };
}

export function formatTipBlocks(rawTip: string | null | undefined): TipBlock[] {
  const normalized = String(rawTip || "").replace(/\r\n?/g, "\n").trim();
  if (!normalized) return [];

  const blocks: TipBlock[] = [];
  const rawLines = normalized
    .split(/\n+/)
    .map((line) => line.trim())
    .filter(Boolean);

  for (const rawLine of rawLines) {
    for (const numberedSegment of splitInlineNumberedSteps(rawLine)) {
      for (const segment of splitInlineBullets(numberedSegment)) {
        blocks.push(parseLineToBlock(segment));
      }
    }
  }

  return blocks;
}
