from whitenoise.storage import CompressedManifestStaticFilesStorage


class LenientCompressedManifestStaticFilesStorage(CompressedManifestStaticFilesStorage):
    """
    Same as WhiteNoise's manifest storage, but tolerant of JS/CSS files that
    reference missing assets (e.g. third-party sourceMappingURL comments
    pointing to .map files that were never shipped, like django-passkeys'
    bootstrap-toggle.min.js). The file is still collected — it just isn't
    post-processed — instead of aborting collectstatic.
    """

    def post_process(self, *args, **kwargs):
        for name, hashed_name, processed in super().post_process(*args, **kwargs):
            if isinstance(processed, Exception):
                continue
            yield name, hashed_name, processed
