export const dateLabel = (value) =>
  value ? new Date(value).toLocaleDateString('en-ZM', { day: 'numeric', month: 'long', year: 'numeric' }) : ''
