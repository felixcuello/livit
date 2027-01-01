# Livit

White label try-on for online stores.
The customers of a store upload a photo of their home, choose an object and replace it with a product of the store's catalog.
Livit detects the objects, searches the catalog of the store and generates the new image.

- `/` is the public site of Livit, and `/demo` the form to ask for a demo. The livit admin reads the requests in `/admin/demos`.
- `/v1` is the API that the stores use.
- `/admin`, `/panel` and `/analytics` are described below.
- `/embed` is the try-on that the stores insert in their sites, and `/embed.js` the script that opens it.

The app downloads the Hugging Face model (OWLv2, about 600 MB) the first time it starts, into the `hf_cache` volume.
Until it ends, `/v1/detect` answers at once with a 503 and the code `detector_loading`; the log says when the model is ready.
If the download fails, the code is `detector_unavailable`, the log has the reason, and the next photo after 30 seconds tries again.
The `HF_TOKEN` warning of Hugging Face is not an error: the model is public. Setting `HF_TOKEN` in `.env` is optional, and helps if Hugging Face limits the downloads without an account.
The proofs of concept in `search_objects/poc/` are not part of the app.

## Database

Flask uses Flask-SQLAlchemy (ORM) and Flask-Migrate / Alembic (migrations), with PyMySQL against the Compose `db` service.

If you come from Rails:

```
Rails                         Flask
-------------------------     --------------------------------
ActiveRecord                  Flask-SQLAlchemy
db/migrate                    search_objects/migrations/
rails db:migrate              make db-upgrade
rails db:rollback             docker compose run --rm web flask db downgrade
rails g migration             make db-migrate MSG='create whatever'
```

Commands:

```
make db-ping      # SELECT 1 against MySQL
make db-upgrade   # apply migrations (flask db upgrade)
make db-migrate   # autogenerate from models: make db-migrate MSG='create products'
```

Add a model under `search_objects/app/models/`, then `make db-migrate MSG='...'` and `make db-upgrade`.
`flask db migrate` diffs models against the database, like schema changes followed by `db:migrate`.

## Stores, API keys and limits

The words of the product, and their names in the code:

```
livit admin     someone from Livit            User without a store
cliente         a business that hires Livit   Store
usuario final   a customer of a cliente       Visit (anonymous)
```

Products, photos, keys, limits and usage belong to one store.

Everyone logs in at `/login`, and there are two roles:

```
Livit admin   /admin   every store: usage, cost, limits, sites, users, API keys, analytics and demo requests
client        /panel   only their store: usage and API keys; limits are read only; analytics if they pay for it
```

A Livit admin adds the users of a store, and gives each one a link to choose a password.
The link works once and expires in 7 days. The app sends no emails.
These pages and `/analytics` have light, dark and system colors; the choice is saved in the browser (`static/js/theme.js`).

These pages and `/analytics` stay closed until `SECRET_KEY` is set. To create the first Livit admin:

```
make db-migrate
make admin-create EMAIL=you@example.com
```

There are two kinds of key, and each one is shown only once, when it is created:

```
lvt_pub_...  goes in the store's web page; works only from the sites listed in the store
lvt_sec_...  goes in the store's servers; refused when it comes from a browser
```

Each kind has two slots, primary and secondary, and both work at the same time.
To rotate without an outage, move the system to the secondary key, replace the primary, and move back.
A replaced key stops working at once.

Each store has a limit of requests per minute, requests per month and replacements per month.
Months start on day 1 at 00:00 UTC. A replacement that fails is not counted.
A copied public key can still be used outside a browser, so the limits are what bounds the cost.

### API

Send the key as `Authorization: Bearer <key>`.

```
POST /v1/visits                  start a visit: {"visit_id": "..."}
POST /v1/detect                  form: image, threshold (optional), sample (optional)
GET  /v1/products?label=espejo   products of the store for a kind of object
GET  /v1/products?sku=100        the product with that SKU
POST /v1/replace                 form: image, product_uuid, label, xmin, ymin, xmax, ymax,
                                 image_width and image_height (size of the photo the box refers to)
```

`/v1/detect` starts a visit when there is none. Send its `visit_id` in the `X-Livit-Visit` header of the
following calls, because the combinations of products of a visit are known only that way.
`sample` is the name of the photo when it is an example of the site, so its objects are not counted as demand.
`/v1/replace` answers with a PNG image. Errors are `{"error": {"code": "...", "message": "..."}}`.
Over a limit the status is 429, and `Retry-After` has the seconds to wait.

### Catalog

Each store loads its own products with its secret key. A product is identified by the SKU of the store:

```
PUT    /v1/catalog/<sku>                 JSON: name, description, provider, url, replace_prompt
PUT    /v1/catalog/<sku>/photos/<file>   the photo as the body (.jpg, .jpeg, .png or .webp)
GET    /v1/catalog/<sku>
DELETE /v1/catalog/<sku>
```

`PUT` creates or updates, and only changes the fields that are sent.
The search looks for the label of the object ("espejo", "piso"...) in the name and the description.
The first photo that was added is the one sent to the image model, and `replace_prompt` has notes for that product.
`url` is the page of the product in the site of the store, and the try-on links to it.
These requests count against the limits of the store.

### Embedded try-on

The panels have both codes ready to copy, and the color and logo that the try-on shows.
Inside a page, like a video:

```html
<iframe src="https://livit/embed?key=lvt_pub_..." title="Probalo en tu ambiente" width="100%" height="720" style="border:0"></iframe>
<script src="https://livit/embed.js" async></script>
```

The script is only needed so the try-on can take the whole screen on phones.
As a button that opens it in a window, with a product already chosen (`data-livit-sku` is optional):

```html
<button type="button" data-livit-key="lvt_pub_..." data-livit-sku="100">Probalo en tu ambiente</button>
<script src="https://livit/embed.js" async></script>
```

Browsers show `/embed` only inside the sites listed in the store (`frame-ancestors`).
The page is Livit's own, so it calls the API with a token made from the public key, which lasts 12 hours.
The token stops working when the key is replaced, so a rotation includes changing the key in the inserted code.
It needs `SECRET_KEY`. Set `PUBLIC_BASE_URL` too, because the codes to copy use it.
If the site of a store has its own Content-Security-Policy, it must allow Livit in `script-src` and `frame-src`.

### Tests

`make test` uses a separate database, `<MYSQL_DATABASE>_test`. The detector and the image model are faked.

## Analytics

`GET /analytics` shows a live dashboard, for Livit admins only. It adds up every store, or shows one with `?store=<uuid>`.
`GET /panel/analytics` is the same page for the users of a store, with only its data.
It is a paid service: a Livit admin turns it on in the settings of the store, and it starts turned off.
Each page polls its own data endpoint (the same path plus `/data`) every 2 seconds, and draws the charts with Chart.js (vendored in `app/static/vendor/`).
The timeframe is chosen on the page (15m, 1h, 2h, 1d, 1w, 1mo or a custom window) and kept in the URL.
The same choice goes to the data endpoint as `?range=1d` or `?from=<ISO>&to=<ISO>`, and it filters every number on the page.

These tables hold the data, and every write is logged and ignored if it fails, so analytics never break the app:

```
visits               one row per anonymous use; it ties together the rows below
product_searches     one row per product search; zero results is demand the store does not cover
photo_submissions    one row per photo sent to detection (source: upload or sample)
detected_objects     the labels found in uploaded photos only, never in sample photos
object_replacements  one row per successful replacement: object type, catalog product and tokens used
```

Detected objects of sample photos are skipped on purpose, because they always give the same objects.
Replacements are counted for sample photos too.

## Storage (Silo / S3)

Images live in a Silo bucket (MinIO-compatible, `pgsty/silo`).
The `silo-init` service creates the bucket on `docker compose up`.
Anyone can read an object by URL, but only the app key can write.
The `images.uri` column stores the object key, and `storage.public_url(key)` returns the path `/media/<key>`.
The app serves that path by reading the bucket, so browsers (and tunnels) only need to reach the web app, never port 9000.
The admin console is at http://localhost:9001 (log in with `S3_ROOT_USER` / `S3_ROOT_PASSWORD`).

### Replace an object in the photo

`POST /v1/replace` sends the photo and the first photo of the product to the OpenAI image edit API.
The prompt is the general prompt in `app/services/replacement.py`, plus the position of the object, plus the `replace_prompt` of the product.
The image model can be changed with the `OPENAI_IMAGE_MODEL` environment variable.
The result is not saved.

### List products

```python
from app.models import Product
[(p.id, p.name) for p in Product.query.order_by(Product.id).all()]
```

Or print one per line:

```python
for p in Product.query.order_by(Product.id).all(): print(p.id, p.name)

```

Add a blank line (Enter) after the `for` line to run it.

### Create an image from scratch (and get its UUID)

Load a product with the API first. Then open `docker compose run --rm web flask shell`, list the products to find the `product_id`, and paste the snippet below.
It draws an image with Pillow, uploads it to Silo and inserts the `images` row.
Any format Pillow can write works (PNG, JPEG, JPG, TIFF, WEBP, GIF, BMP, ...).
The function has no blank lines inside it on purpose, so it pastes into the REPL.

```python
import io
import uuid

from PIL import Image as PilImage, ImageDraw

from app.extensions import db
from app.models import Image, Product
from app.services import storage

# Pillow format names; "JPG" is accepted as an alias of "JPEG".
FORMAT_ALIASES = {"JPG": "JPEG", "TIF": "TIFF"}


def create_image(product, fmt="PNG", size=(400, 300), color=(200, 80, 60)):
    """Draw a solid image, upload it to Silo and store its row. Returns the Image."""
    fmt = FORMAT_ALIASES.get(fmt.upper(), fmt.upper())
    pil = PilImage.new("RGB", size, color)
    ImageDraw.Draw(pil).text((10, 10), f"{product.name} ({fmt})", fill="white")
    buffer = io.BytesIO()
    pil.save(buffer, format=fmt)
    image = Image(product_id=product.id, uuid=str(uuid.uuid4()), uri="pending")
    image.uri = f"products/{product.uuid}/{image.uuid}.{fmt.lower()}"
    content_type = PilImage.MIME[fmt]
    storage.upload_image(image.uri, buffer.getvalue(), content_type)
    db.session.add(image)
    db.session.commit()
    return image

product_id = 2  # an id from the product list
product = db.session.get(Product, product_id)
image = create_image(product, "PNG")  # also "JPEG", "JPG", "TIFF", "WEBP", "GIF", "BMP"
image.uuid, storage.public_url(image.uri)
```

The last line returns the image UUID and its public URL, for example:

```
('5e3e0017-2ec7-4b3c-b93e-003e32727a7c', 'http://localhost:9000/search-objects/products/<product uuid>/5e3e0017-2ec7-4b3c-b93e-003e32727a7c.png')
```

### Upload an existing image file

Put the file in `search_objects/.tmp/`.
Only `search_objects/` is mounted into the container, so the file is visible there as `/app/.tmp/<name>`.
The `.tmp/` folder is in `.gitignore`, so the file is not committed.
Do not copy files into the Silo data volume by hand: Silo has its own on-disk format, so the file must be uploaded through the S3 API.

Paste this in the same `flask shell` session, after the snippet above (it reuses its imports).
The format and content type are read from the file itself.

```python
def create_image_from_file(product, path):
    """Upload an existing image file to Silo and store its row. Returns the Image."""
    with PilImage.open(path) as pil:
        fmt = pil.format
    with open(path, "rb") as file:
        data = file.read()
    image = Image(product_id=product.id, uuid=str(uuid.uuid4()), uri="pending")
    image.uri = f"products/{product.uuid}/{image.uuid}.{fmt.lower()}"
    storage.upload_image(image.uri, data, PilImage.MIME[fmt])
    db.session.add(image)
    db.session.commit()
    return image

product_id = 2  # an id from the product list
product = db.session.get(Product, product_id)
image = create_image_from_file(product, "/app/.tmp/photo.webp")
image.uuid, storage.public_url(image.uri)
```

The upload runs before the database insert, so a row is never created for a missing file.
You can delete the local copy afterwards.
