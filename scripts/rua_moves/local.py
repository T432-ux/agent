"""Pin the off-line text service to a separate loopback endpoint."""

from rua_focus import reader

reader.PORT = 18765
reader.ALIAS = "rua-move-review-cpu"

if __name__ == "__main__":
    reader.main()
