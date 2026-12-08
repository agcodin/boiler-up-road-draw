# Who fills other people's arenas?

An entry for Purdue's Boiler Up, Hammer Data Challenge. It shows how much bigger a host's crowd is than usual when a given NCAA women's basketball team visits.

**View the page** at https://agcodin.github.io/boiler-up-road-draw/

## Rebuilding it

Download `games.parquet` from the data folder linked on the [challenge page](https://www.purdue.edu/idata/lovedata/), install the `duckdb` command line tool, and run

```
python3 build.py games.parquet -o index.html
```

The data comes from ESPN by way of SportsDataverse and is not copied into this repository. The method and its limits are described at the bottom of the page.
