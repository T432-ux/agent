"""An isolated loopback endpoint for CPU development runs only."""

from rua_focus import reader

reader.PORT = 18786
reader.ALIAS = "rua-relative-cpu"

if __name__ == "__main__":
    reader.main()
