import { useRef, useState } from 'react';

interface Props {
  label: string;
  hint?: string;
  multiple?: boolean;
  accept?: string;
  files: File[];
  onFiles: (files: File[]) => void;
  disabled?: boolean;
}

/** Drag & drop + click file picker used by the New Run form. */
export default function FileDrop({
  label,
  hint,
  multiple = false,
  accept,
  files,
  onFiles,
  disabled = false,
}: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  function add(list: FileList | null) {
    if (!list || disabled) return;
    const incoming = Array.from(list);
    if (multiple) {
      const seen = new Set(files.map((f) => `${f.name}:${f.size}`));
      const merged = [...files];
      for (const f of incoming) {
        const key = `${f.name}:${f.size}`;
        if (!seen.has(key)) {
          seen.add(key);
          merged.push(f);
        }
      }
      onFiles(merged);
    } else {
      onFiles(incoming.slice(0, 1));
    }
  }

  return (
    <div className="field">
      <span className="field-label" id={`filedrop-label-${label}`}>
        {label}
      </span>
      <div
        className={`filedrop ${dragging ? 'is-drag' : ''} ${disabled ? 'is-disabled' : ''}`}
        role="button"
        tabIndex={disabled ? -1 : 0}
        aria-labelledby={`filedrop-label-${label}`}
        aria-disabled={disabled || undefined}
        onClick={() => !disabled && inputRef.current?.click()}
        onKeyDown={(e) => {
          if (!disabled && (e.key === 'Enter' || e.key === ' ')) {
            e.preventDefault();
            inputRef.current?.click();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          add(e.dataTransfer.files);
        }}
      >
        <span className="filedrop-icon" aria-hidden="true">
          ⤒
        </span>
        <span className="filedrop-text">
          {files.length > 0
            ? files.map((f) => f.name).join(', ')
            : 'Drop files here or click to browse'}
        </span>
        {files.length > 0 && (
          <button
            type="button"
            className="filedrop-clear"
            aria-label={`Clear ${label}`}
            onClick={(e) => {
              e.stopPropagation();
              onFiles([]);
              if (inputRef.current) inputRef.current.value = '';
            }}
          >
            ×
          </button>
        )}
        <input
          ref={inputRef}
          type="file"
          className="visually-hidden"
          accept={accept}
          multiple={multiple}
          disabled={disabled}
          aria-label={label}
          onChange={(e) => add(e.target.files)}
        />
      </div>
      {hint && <span className="field-hint">{hint}</span>}
    </div>
  );
}
