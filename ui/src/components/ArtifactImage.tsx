import { useEffect, useState } from 'react';
import { artifactUrl } from '../api';

interface Props {
  runId?: string;
  path?: string | null;
  alt?: string;
  className?: string;
  /** Cache-busting version for mutable artifact paths (e.g. run.updated_at). */
  version?: string | number | null;
  /** Rendered instead of the image when path is missing. */
  fallbackText?: string;
  /** object-fit style for the img element. */
  fit?: 'cover' | 'contain';
}

/**
 * Artifact image with loading + broken-link handling. Never uses
 * dangerouslySetInnerHTML; alt text is plain React content.
 */
export default function ArtifactImage({
  runId,
  path,
  alt = '',
  className = '',
  version,
  fallbackText = 'No image',
  fit = 'cover',
}: Props) {
  const [state, setState] = useState<'idle' | 'loading' | 'ok' | 'error'>(
    'idle',
  );
  const url = path ? artifactUrl(runId, path, version) : '';

  useEffect(() => {
    setState(url ? 'loading' : 'idle');
  }, [url]);

  if (!url) {
    return (
      <div className={`artifact-img empty ${className}`} role="img" aria-label={alt || fallbackText}>
        <span className="artifact-empty-text">{fallbackText}</span>
      </div>
    );
  }

  return (
    <div className={`artifact-img ${className}`}>
      {state !== 'ok' && (
        <span className="artifact-placeholder" aria-hidden="true">
          {state === 'error' ? '⚠' : '…'}
        </span>
      )}
      <img
        src={url}
        alt={alt}
        loading="lazy"
        decoding="async"
        className={state === 'ok' ? 'is-on' : 'is-off'}
        style={{ objectFit: fit }}
        onLoad={() => setState('ok')}
        onError={() => setState('error')}
      />
      {state === 'error' && (
        <span className="artifact-error-text" title={url}>
          {alt || fallbackText}
        </span>
      )}
    </div>
  );
}
