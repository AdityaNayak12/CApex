// Indian-format currency helpers.
export const inr = (n: number) => {
  const neg = n < 0;
  const s = Math.abs(n).toFixed(0);
  const last3 = s.slice(-3);
  const rest = s.slice(0, -3);
  const grouped = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return (neg ? "-" : "") + "₹" + (rest ? grouped + "," : "") + last3;
};

export const lakh = (n: number) => `₹${(n / 100000).toFixed(n >= 10000000 ? 0 : 1)}L`;
export const crore = (n: number) => `₹${(n / 10000000).toFixed(2)} Cr`;
