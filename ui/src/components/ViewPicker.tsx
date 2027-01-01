import { VIEW_OPTIONS, ALL_VIEW_NAMES, RECOMMENDED_VIEW_NAMES, MIN_VIEWS } from '../views';

interface ViewPickerProps {
  value: string[];
  onChange: (names: string[]) => void;
  disabled?: boolean;
}

/**
 * Toggleable camera plan: 6 recommended axis views (baseline for good bake
 * coverage) + 4 optional diagonal views (extra coverage, extra paid calls).
 */
export default function ViewPicker({ value, onChange, disabled }: ViewPickerProps) {
  const chosen = new Set(value);
  const recommended = VIEW_OPTIONS.filter((v) => v.tier === 'recommended');
  const optional = VIEW_OPTIONS.filter((v) => v.tier === 'optional');

  const ordered = (next: Set<string>) => ALL_VIEW_NAMES.filter((n) => next.has(n));

  const toggle = (name: string) => {
    if (disabled) return;
    const next = new Set(chosen);
    if (next.has(name)) {
      if (next.size <= MIN_VIEWS) return;
      next.delete(name);
    } else {
      next.add(name);
    }
    onChange(ordered(next));
  };

  const setPreset = (names: string[]) => {
    if (disabled) return;
    onChange(ALL_VIEW_NAMES.filter((n) => names.includes(n)));
  };

  const renderGroup = (title: string, items: typeof VIEW_OPTIONS, cls: string) => (
    <div className={`view-group ${cls}`}>
      <span className="view-group-title">{title}</span>
      <div className="map-toggles">
        {items.map((v) => {
          const checked = chosen.has(v.name);
          const locked = checked && value.length <= MIN_VIEWS;
          return (
            <label
              key={v.name}
              className={`toggle-chip view-chip ${checked ? 'is-on' : ''}`}
              title={`${v.help}${locked ? ' — minimum selection reached' : ''}`}
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={disabled || locked}
                onChange={() => toggle(v.name)}
              />
              <span>{v.label}</span>
              {v.tier === 'optional' && <em className="view-tier-tag">optional</em>}
            </label>
          );
        })}
      </div>
    </div>
  );

  return (
    <div className="view-picker">
      <div className="view-picker-head">
        <span className="view-count">
          <strong>{value.length}</strong> view{value.length === 1 ? '' : 's'} selected
        </span>
        <span className="view-presets">
          <button
            type="button"
            className="link-btn"
            disabled={disabled}
            onClick={() => setPreset(RECOMMENDED_VIEW_NAMES)}
            title="Recommended minimum: the 6 axis views"
          >
            Recommended ({RECOMMENDED_VIEW_NAMES.length})
          </button>
          <span className="muted">·</span>
          <button
            type="button"
            className="link-btn"
            disabled={disabled}
            onClick={() => setPreset(ALL_VIEW_NAMES)}
            title="All 10 views: axis views + 4 diagonals for extra coverage"
          >
            All ({ALL_VIEW_NAMES.length})
          </button>
        </span>
      </div>
      {renderGroup('Recommended minimum — good bake coverage', recommended, 'is-recommended')}
      {renderGroup('Optional — extra coverage (+1 paid call each)', optional, 'is-optional')}
      <span className="field-hint">
        {value.length < RECOMMENDED_VIEW_NAMES.length
          ? `Fewer than the ${RECOMMENDED_VIEW_NAMES.length} recommended views — bake coverage may show unseen areas. `
          : ''}
        Image providers make 1 paid call per view plus 1 look sheet ({value.length + 1} calls); at least {MIN_VIEWS} views required.
      </span>
    </div>
  );
}
