interface ErrorNoticeProps {
  message: string | null;
  onDismiss: () => void;
}

export default function ErrorNotice({ message, onDismiss }: ErrorNoticeProps) {
  if (!message) return null;

  return (
    <div className="error-notice" role="alert" aria-live="assertive" aria-atomic="true">
      <svg
        className="error-notice__icon"
        aria-hidden="true"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={2}
          d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"
        />
      </svg>

      <div className="error-notice__content">
        <h2 className="error-notice__title">Workspace error</h2>
        <p className="error-notice__message">{message}</p>
      </div>

      <button type="button" className="error-notice__dismiss" onClick={onDismiss}>
        Dismiss error
      </button>
    </div>
  );
}
