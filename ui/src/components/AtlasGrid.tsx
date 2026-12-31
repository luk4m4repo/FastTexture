import ArtifactImage from './ArtifactImage';
import EmptyState from './EmptyState';

export interface AtlasEntry {
  name: string;
  path: string;
  hint: string;
}

const CHANNEL_HINTS: Array<[RegExp, string]> = [
  [/base.?color|albedo|diffuse|colou?r/i, 'sRGB · BaseColor'],
  [/normal/i, 'Linear · Normal'],
  [/rough/i, 'Linear · Roughness'],
  [/metal/i, 'Linear · Metallic'],
  [/ao|ambient/i, 'Linear · Ambient occlusion'],
  [/height|disp/i, 'Linear · Height'],
  [/orm|arm/i, 'Linear · R+G+B = AO·Rough·Metal'],
  [/mask/i, 'Mask'],
  [/emiss/i, 'sRGB · Emissive'],
];

export function atlasEntries(atlas: unknown): AtlasEntry[] {
  if (!atlas) return [];
  const out: AtlasEntry[] = [];
  const push = (name: string, path: unknown) => {
    if (typeof path === 'string' && path) {
      const hit = CHANNEL_HINTS.find(([re]) => re.test(name));
      out.push({ name, path, hint: hit ? hit[1] : 'Texture map' });
    }
  };
  if (Array.isArray(atlas)) {
    atlas.forEach((entry, i) => {
      if (typeof entry === 'string') push(`map ${i + 1}`, entry);
      else if (entry && typeof entry === 'object') {
        const rec = entry as Record<string, unknown>;
        const name =
          (typeof rec.name === 'string' && rec.name) ||
          (typeof rec.map === 'string' && rec.map) ||
          `map ${i + 1}`;
        push(name, rec.path ?? rec.file ?? rec.url);
      }
    });
  } else if (typeof atlas === 'object') {
    for (const [name, path] of Object.entries(atlas as Record<string, unknown>)) {
      push(name, path);
    }
  }
  return out;
}

interface Props {
  runId?: string;
  atlas: unknown;
  selected?: string | null;
  onSelect?: (name: string) => void;
  columns?: number;
}

/** Grid of every UV atlas map; clicking selects it for the inspector. */
export default function AtlasGrid({
  runId,
  atlas,
  selected,
  onSelect,
  columns = 3,
}: Props) {
  const entries = atlasEntries(atlas);

  if (entries.length === 0) {
    return (
      <EmptyState
        icon="▦"
        title="No UV atlas yet"
        hint="Once the PBR node finishes, every generated map appears here."
      />
    );
  }

  return (
    <div
      className="atlas-grid"
      style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
    >
      {entries.map((entry) => {
        const isSel = selected === entry.name;
        const card = (
          <>
            <ArtifactImage
              runId={runId}
              path={entry.path}
              alt={`${entry.name} texture map`}
              fit="contain"
              fallbackText="missing"
            />
            <div className="atlas-card-meta">
              <span className="atlas-name">{entry.name}</span>
              <span className="atlas-hint">{entry.hint}</span>
            </div>
          </>
        );
        return onSelect ? (
          <button
            key={entry.name}
            type="button"
            className={`atlas-card ${isSel ? 'is-selected' : ''}`}
            aria-pressed={isSel}
            onClick={() => onSelect(entry.name)}
          >
            {card}
          </button>
        ) : (
          <div key={entry.name} className="atlas-card">
            {card}
          </div>
        );
      })}
    </div>
  );
}
