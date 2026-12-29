const svg = document.getElementById('chart');
const tip = document.getElementById('tip');
const cross = document.getElementById('cross');
const day = new Intl.DateTimeFormat(`${document.documentElement.lang}-u-nu-latn`, {
  dateStyle: 'medium',
  timeZone: 'UTC',
});

function hide() {
  tip.style.display = 'none';
  cross.style.visibility = 'hidden';
}

/** The price a shop had at that second: the last change before it. */
function priceAt(line, seconds) {
  const point = line.p.findLast(([at]) => at <= seconds);
  if (!point || !point[1]) return null;
  return point[2] ? point[1] : `${point[1]} (${SOLD_OUT})`;
}

svg.onpointermove = (e) => {
  const box = svg.getBoundingClientRect();
  const x = ((e.clientX - box.left) / box.width) * DATA.w;
  const seconds = ((x - DATA.left) / (DATA.right - DATA.left)) * DATA.span;
  if (seconds < 0 || seconds > DATA.span) return hide();

  cross.setAttribute('x1', x);
  cross.setAttribute('x2', x);
  cross.style.visibility = 'visible';

  const title = document.createElement('b');
  title.textContent = day.format((DATA.t0 + seconds) * 1000);
  tip.replaceChildren(title);
  for (const line of DATA.lines) {
    const price = priceAt(line, seconds);
    if (price === null) continue;
    const row = document.createElement('div');
    const mark = document.createElement('i');
    mark.style.background = line.c === '#1d2327' ? '#fff' : line.c;
    row.append(mark, `${line.n}: ${price}`);
    tip.append(row);
  }
  tip.style.display = 'block';
  tip.style.left = `${Math.min(e.clientX - box.left + 34, box.width - tip.offsetWidth)}px`;
  tip.style.top = `${Math.max(0, e.clientY - box.top - 20)}px`;
};
svg.onpointerleave = hide;
