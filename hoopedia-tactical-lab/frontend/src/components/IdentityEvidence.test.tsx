import { renderToStaticMarkup } from 'react-dom/server';
import { expect, it } from 'vitest';
import { IdentityStatus, JerseyEvidence } from './IdentityEvidence';

const track = { is_confirmed: false, player_id: 'p', jersey_number: '00', ocr_votes: { '0': 1.125, '00': 5 } };

it('keeps name and number suggestions distinct from confirmed identities', () => {
  expect(renderToStaticMarkup(<IdentityStatus lang="zh" track={track} />)).toContain('姓名候选');
  expect(renderToStaticMarkup(<IdentityStatus lang="zh" track={{ ...track, player_id: null }} />)).toContain('号码候选');
  const confirmed = { ...track, is_confirmed: true };
  expect(renderToStaticMarkup(<IdentityStatus lang="en" track={confirmed} />)).toContain('Confirmed');
  expect(renderToStaticMarkup(<JerseyEvidence lang="zh" track={confirmed} />)).toBe('');
});

it('shows weighted OCR evidence for both zero jerseys without turning votes into probabilities', () => {
  const html = renderToStaticMarkup(<JerseyEvidence lang="zh" track={track} />);
  expect(html).toMatch(/#00 × 5.*#0 × 1.125/);
  expect(html).not.toContain('%');
  expect(renderToStaticMarkup(<JerseyEvidence lang="en" track={{ ...track, ocr_votes: {} }} />)).toBe('');
});
