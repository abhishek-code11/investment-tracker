import { useId } from 'react';

/**
 * One labelled control. Errors are wired with aria-describedby / aria-invalid
 * so a screen reader announces them, not just the red border.
 */
export function Field({ label, error, hint, required, children, htmlFor }) {
  const generated = useId();
  const id = htmlFor || generated;
  const describedBy = [error && `${id}-error`, hint && `${id}-hint`].filter(Boolean).join(' ');

  return (
    <div className="field">
      <label htmlFor={id}>
        {label}
        {required && (
          <span className="req" aria-hidden="true">
            *
          </span>
        )}
        {required && <span className="visually-hidden"> (required)</span>}
      </label>
      {children({ id, 'aria-invalid': error ? 'true' : undefined, 'aria-describedby': describedBy || undefined })}
      {hint && (
        <span className="field-hint" id={`${id}-hint`}>
          {hint}
        </span>
      )}
      {error && (
        <span className="field-error" id={`${id}-error`} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

export function TextInput({ label, error, hint, required, prefix, ...rest }) {
  return (
    <Field label={label} error={error} hint={hint} required={required}>
      {(aria) =>
        prefix ? (
          <span className="prefix-wrap">
            <span className="prefix">{prefix}</span>
            <input className="control num" required={required} {...aria} {...rest} />
          </span>
        ) : (
          <input className="control" required={required} {...aria} {...rest} />
        )
      }
    </Field>
  );
}

/**
 * Money and quantity input. `inputMode="decimal"` gives phones a numeric pad,
 * and `step` keeps browser validation from rejecting fractional units.
 */
export function NumberInput({ decimals = 2, ...props }) {
  return (
    <TextInput
      type="number"
      inputMode="decimal"
      step={decimals === 0 ? '1' : `0.${'0'.repeat(decimals - 1)}1`}
      min="0"
      {...props}
    />
  );
}

export function DateInput(props) {
  // Native date input: correct locale, correct keyboard, zero dependencies.
  return <TextInput type="date" {...props} />;
}

export function SelectInput({ label, error, hint, required, options, ...rest }) {
  return (
    <Field label={label} error={error} hint={hint} required={required}>
      {(aria) => (
        <select className="control" required={required} {...aria} {...rest}>
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      )}
    </Field>
  );
}

export function TextArea({ label, error, hint, ...rest }) {
  return (
    <Field label={label} error={error} hint={hint}>
      {(aria) => <textarea className="control" {...aria} {...rest} />}
    </Field>
  );
}
