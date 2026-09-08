import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Fetch-on-mount with loading / error / reload, and in-flight requests aborted
 * when the inputs change so a slow response cannot overwrite a fresh one.
 *
 * `loader` must be stable (wrap it in useCallback) - it is the dependency.
 */
export function useResource(loader, { skip = false } = {}) {
  const [state, setState] = useState({ status: skip ? 'idle' : 'loading', data: null, error: null });
  const controllerRef = useRef(null);

  const run = useCallback(async () => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;

    setState((previous) => ({ ...previous, status: 'loading', error: null }));
    try {
      const data = await loader({ signal: controller.signal });
      if (!controller.signal.aborted) setState({ status: 'success', data, error: null });
    } catch (error) {
      if (error.name === 'AbortError' || controller.signal.aborted) return;
      setState({ status: 'error', data: null, error });
    }
  }, [loader]);

  useEffect(() => {
    if (skip) return undefined;
    run();
    return () => controllerRef.current?.abort();
  }, [run, skip]);

  return { ...state, reload: run, setData: (data) => setState({ status: 'success', data, error: null }) };
}

/** Debounce a fast-changing value (search boxes) to keep requests down. */
export function useDebounced(value, delay = 300) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/** Submit helper: one place for pending state, API field errors and success. */
export function useSubmit(action) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});

  const submit = useCallback(
    async (...args) => {
      setPending(true);
      setError(null);
      setFieldErrors({});
      try {
        return await action(...args);
      } catch (caught) {
        setError(caught.message);
        setFieldErrors(caught.fieldErrors || {});
        throw caught;
      } finally {
        setPending(false);
      }
    },
    [action],
  );

  return { submit, pending, error, fieldErrors, clearError: () => setError(null) };
}
