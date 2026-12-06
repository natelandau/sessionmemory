---
title: Product images are served only at widths 320, 640, 960, and 1440
uuid: c8847117-fdc1-4a81-bdab-1fc47c01e334
summary: The image route /img/<hash>/<width>.webp accepts only the widths in images.widths and returns
  400 unsupported_width for any other, so a crawler cannot fill the image cache with arbitrary sizes;
  views pick from the list through srcset.
created: '2026-06-24T10:32:59Z'
updated: '2026-06-24T10:32:59Z'
---
Originals are uploaded through the admin and stored under their content hash. The
storefront requests resized copies:

```
/img/9c1e4b7a2f/640.webp
```

The first time a size is requested, the `pixelbrine` worker resizes the original and
stores the result next to it; later requests are served from storage with
`Cache-Control: public, max-age=31536000, immutable`, which is safe because the hash
changes whenever the image does.

Any width was accepted at first. A scraper requested every width from 1 to 2000 for
each of a few hundred images, and the resize worker queue backed up for an hour while
product photos uploaded that morning stayed blank.

Now `images.widths = [320, 640, 960, 1440]`. Other widths get:

```
400 {"error":"unsupported_width","allowed":[320,640,960,1440]}
```

The view helper `productImage(img, sizes)` writes a `srcset` with all four widths
and lets the browser choose. Do not hand-write image URLs in templates.

Formats: WebP only. Originals over 12 MB or 6000 px on a side are refused at upload.

## Read when

- an image URL returns 400
- adding a new image size to a layout
