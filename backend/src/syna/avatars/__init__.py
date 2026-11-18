"""Profile photos: the picture a person chooses, drawn wherever they appear.

* A photo is a PNG, JPEG or WebP image, recognized from its content like custom
  emoji (``syna.messaging.emoji``): only its header is read, never the pixels.
  At most :data:`~syna.limits.AVATAR_MAX_BYTES` and
  :data:`~syna.limits.AVATAR_MAX_PIXELS` on each side. The web app crops it and
  sends a 512 x 512 WebP or JPEG drawn on a canvas, without camera metadata.
* It is stored through ``syna.storage`` under ``avatars/<user id>/``; the key
  is kept on the user (``User.avatar_key``) and names a version, so a new photo
  has a new address (``avatar_url``). The browser keeps it privately and asks
  again at every use (``ETag`` of the version, 304 when unchanged), so who lost
  access is not shown it from the cache.
  Replacing or removing it deletes the old file once the change is committed;
  deactivating the account removes it too.
* It is served only to the people who see the person: the rule of presence and
  status (``realtime.to_person``), so the members of a workspace they share, and
  a guest only the people of conversations the guest can read now. Anyone else
  gets the same 404 as for a person without a photo.
* When it changes, ``avatar.changed`` reaches those same people at once.
* Exports, public shared pages, e-mails and the agent server never carry it.
"""
