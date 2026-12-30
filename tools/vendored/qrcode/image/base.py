class BaseImage:
    """Minimaler Stub — wir nutzen qr.modules direkt, nie make_image()."""
    def __init__(self, border, width, box_size, *args, **kwargs):
        pass
    def drawrect(self, row, col):
        pass
    def save(self, stream, kind=None):
        pass
