const find = document.getElementById('find');
const above = document.getElementById('above');
const rows = [...document.querySelectorAll('#table tbody tr')];

function sift() {
  const words = find.value.trim().toLowerCase().split(/\s+/);
  for (const row of rows) {
    const named = words.every((w) => row.dataset.name.includes(w));
    row.hidden = !named || (above?.checked && !('above' in row.dataset));
  }
}

find.oninput = sift;
if (above) above.onchange = sift;
