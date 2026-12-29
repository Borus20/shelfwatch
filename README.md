# Shelfwatch

Watches prices in other shops and tells you what changed. It keeps the history, puts the same product from different shops next to your own price, writes an Excel report and sends messages to Telegram, e-mail or your own system.

Python 3.11+, SQLite, four libraries. No browser to install, no cloud, no subscription.

## Try it without the internet

```
pip install .
shelfwatch demo
```

Three made-up coffee shops start on your computer. The program reads them over HTTP for thirty made-up days, with the usual accidents of the real web: a server that answers 503, a price with a slipped decimal point, a shop that closes for a redesign. Then the comparison opens at http://127.0.0.1:8080.

## Use it

```
shelfwatch init      # writes shelfwatch.toml and my-prices.csv to edit
shelfwatch check     # shows what it can read in every shop, saves nothing
shelfwatch run       # one look, for cron or the Windows task scheduler
shelfwatch watch     # keeps looking, every six hours by default
shelfwatch serve     # the comparison in the browser
shelfwatch report    # the Excel file
```

A shop is described in a few lines:

```toml
[[shop]]
name = "Example shop"
start = "https://example.com/coffee"
item = ".product-card"
next = "a.next-page"
fields.name = "h3"
fields.price = ".price-sale || .price"
fields.url = "a@href"
```

Shops that publish schema.org data on their product pages, as most do for search engines, need only `start` and `follow`.

## What it takes care of

- **A redesign is not a clearance sale.** If half of the products or prices vanish overnight, nothing is overwritten. You get one message that the shop cannot be read, and one when it can again.
- **A slipped decimal point is not a bargain.** A price that jumps by more than 60% has to be seen twice.
- **The same product under different names.** "Kenya Nyeri, 0,25 kg" and "Nyeri Kenya 250g" are one row, 250 g and 1 kg are two. Barcodes decide where there are any.
- **Prices as people write them.** `1.234,50 €`, `$1,299.00`, `1 299 ₽`, `CHF 1'299.90`, `15,-`.
- **Good manners.** It obeys robots.txt and crawl-delay, keeps a pause between requests, and backs off when a shop is in trouble. It does not get around logins, captchas or blocks. Whether you may read a shop is also a matter of its terms and your law: check before you add one.
- **Nothing said twice, nothing lost.** A message that could not be delivered goes out with the next one.
- **Text from the web stays text.** It cannot become a script on the page or a formula in Excel.

Passwords and tokens come from environment variables, not from the config file: `SHELFWATCH_TELEGRAM_TOKEN`, `SHELFWATCH_SMTP` (`host:port`), `SHELFWATCH_SMTP_USER`, `SHELFWATCH_SMTP_PASSWORD`, `SHELFWATCH_SMTP_FROM`.

The page has no login. It listens on 127.0.0.1 only; put it behind something with a password before you open it to a network. Reports speak English, German and Russian.

## Tests

`python -m unittest discover -s tests`: 30 tests, about twelve seconds. The last group plays the whole demo month over real HTTP and compares the result with what the shops really showed.

© All rights reserved.
