export interface ViewOption {
  name: string;
  label: string;
  tier: 'recommended' | 'optional';
  help: string;
}

/**
 * Keep in sync with src/fasttexture/geometry/cameras.py VIEW_CATALOG.
 * "recommended" views are the minimum baseline for good bake coverage;
 * "optional" diagonal views add extra coverage for hard-to-reach areas.
 */
export const VIEW_OPTIONS: ViewOption[] = [
  { name: 'front', label: 'Front', tier: 'recommended', help: 'front orthographic view (-Y)' },
  { name: 'back', label: 'Back', tier: 'recommended', help: 'rear orthographic view (+Y)' },
  { name: 'right', label: 'Right', tier: 'recommended', help: 'right side view (+X)' },
  { name: 'left', label: 'Left', tier: 'recommended', help: 'left side view (-X)' },
  { name: 'top', label: 'Top', tier: 'recommended', help: 'top-down view (+Z)' },
  { name: 'bottom', label: 'Bottom', tier: 'recommended', help: 'underside view (-Z) — untick for objects that sit on a base' },
  { name: 'front_left', label: 'Front-left 3/4', tier: 'optional', help: '45° diagonal between front and left' },
  { name: 'front_right', label: 'Front-right 3/4', tier: 'optional', help: '45° diagonal between front and right' },
  { name: 'back_left', label: 'Back-left 3/4', tier: 'optional', help: '45° diagonal between back and left' },
  { name: 'back_right', label: 'Back-right 3/4', tier: 'optional', help: '45° diagonal between back and right' },
];

export const ALL_VIEW_NAMES = VIEW_OPTIONS.map((v) => v.name);
export const RECOMMENDED_VIEW_NAMES = VIEW_OPTIONS.filter((v) => v.tier === 'recommended').map((v) => v.name);
export const OPTIONAL_VIEW_NAMES = VIEW_OPTIONS.filter((v) => v.tier === 'optional').map((v) => v.name);
export const MIN_VIEWS = 3;
