"""Структура HDF5-файла: группы, датасеты, формы, типы, атрибуты, несколько первых значений."""
import sys

import h5py

path, start = sys.argv[1], sys.argv[2] or "/"


def show(name, obj):
    attrs = "".join(" @%s=%s" % (k, str(v)[:40]) for k, v in obj.attrs.items())
    if isinstance(obj, h5py.Dataset):
        head = ""
        if obj.size and obj.ndim:
            head = " начало=%s" % str(obj[(0,) * (obj.ndim - 1)][:5])[:80]
        elif obj.ndim == 0:
            head = " значение=%s" % str(obj[()])[:80]
        print("%s  %s %s%s%s" % (name, obj.shape, obj.dtype, head, attrs))
    else:
        print("%s/%s" % (name, attrs))


with h5py.File(path, "r") as f:
    node = f[start]
    show(start, node)
    if isinstance(node, h5py.Group):
        node.visititems(show)
