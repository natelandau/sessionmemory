---
title: Some camera apps return no data intent, so photo capture always passes a FileProvider URI in EXTRA_OUTPUT
uuid: 8ae090fb-963f-46c9-993d-a944a2af6fc5
summary: Capture never reads the photo from the result intent; it creates the target file
  first, hands its content URI to the camera, and checks that the file is non-empty when
  RESULT_OK comes back.
created: '2026-03-05T11:15:27Z'
updated: '2026-03-05T11:15:27Z'
---
The first version read the photo from `data.getData()`. On two of the six test phones
the camera returned `RESULT_OK` with a null intent, and the app attached nothing.

`PhotoCaptureContract` now:

1. creates `filesDir/media/pending/<mediaId>.jpg` (empty),
2. gets a content URI for it from the `app.fieldnote.android.files` FileProvider,
3. launches `MediaStore.ACTION_IMAGE_CAPTURE` with that URI in `EXTRA_OUTPUT` and
   `FLAG_GRANT_WRITE_URI_PERMISSION`,
4. on `RESULT_OK`, ignores the returned intent and checks the file size.

A zero-byte file after `RESULT_OK` happened once, on a camera app that saved to its
own gallery instead. The app deletes the empty file and shows "The camera did not save
the photo. Try again, or pick it from the gallery." The gallery picker path copies the
picked image into the same pending location.

The FileProvider paths are declared in `res/xml/file_paths.xml` and expose only
`media/pending/`, never the database directory.

## Read when

- photos silently fail to attach on a particular phone
- changing the camera integration
