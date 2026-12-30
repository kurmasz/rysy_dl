## PrairieLearn

PrairieLearn Questions use `rysy_dl` from their `server.py`. PrairieLearn puts the course's `serverFilesCourse` directory on
the Python path, so installing `rysy_dl` into `serverFilesCourse` makes the library available to all questions in the course.
A question can also ship its own small database of circuits chosen for it; see [docs/questions.md](docs/questions.md).

PrairieLearn's Python environment already includes `rysy_dl`'s runtime dependencies (`networkx`, `matplotlib`,
`schemdraw`, and `Pillow`), so only `rysy_dl` itself must be installed (`--no-deps`). (`cairosvg` is used only by a
debugging tool and isn't needed in PrairieLearn.)

The precise installation method depends on whether the user is modifying `rysy_dl`, or simply using the published package.

All of the options below require [Docker](https://www.docker.com/). They run commands inside the
`prairielearn/prairielearn` image so that the result matches the environment questions run in.

### Installing a release from PyPI

For users who do not intend to modify `rysy_dl`, simply run

```
docker run --rm -v /path/to/course:/course prairielearn/prairielearn \
  uv pip install --target /course/serverFilesCourse --no-deps rysy_dl==<version>
```

then commit `serverFilesCourse/rysy_dl` and `serverFilesCourse/rysy_dl-<version>.dist-info`.
(`serverFilesCourse/bin/rysy_dl` and `serverFilesCourse/.lock` are not needed and can be deleted.)  `/path/to/course` is the absolute path name of the cloned git repo for the course in question.

To update, first delete `serverFilesCourse/rysy_dl` and `serverFilesCourse/rysy_dl-*.dist-info`, then run the docker
command again with the new version. (`uv` does not remove files that the new version no longer contains.)

If you have a copy of this repository, `scripts/pl_course.sh` does all of this for you:

```
scripts/pl_course.sh install /path/to/course rysy_dl==<version>
```

### Installing from source (e.g., a fork)

If you have cloned this repository and want to install from source into a course, 
run this command from the repository's root:

```
scripts/pl_course.sh install /path/to/course .
```

This builds a package from the clone (exactly as it would be built for PyPI) and installs it the same way
as a release, replacing any previous copy in the course. Note that it builds from the files in the
clone, including uncommitted changes. The source may also be a git URL, e.g.,
`git+https://github.com/<you>/rysy_dl.git@<tag>`.

### Testing a development copy with a local PrairieLearn

If you are developing `rysy_dl` and want to run it in "editable" mode together a local instance of PrairieLearn, run

```
scripts/pl_course.sh dev /path/to/course
```

This command launches the docker command to run PrairieLearn locally.  (See https://docs.prairielearn.com/installing/#running-instructions for details.)

When launching the docker container, the `pl_course` script mounts `src/rysy_dl` over the course's `serverFilesCourse/rysy_dl`,
hiding any "installed" copy and using your "live" copy instead. If the course doesn't have
`serverFilesCourse/rysy_dl`, Docker creates an empty directory there as a mount point; don't commit it.
If your changes don't show up, restart the container.

Note: `pl_course.sh` does not handle advanced configurations such as multiple courses, external graders, or workspaces. To use
those features in dev mode, add  `-v path_to_rysy_dl/src/rysy_dl:/course/serverFilesCourse/rysy_dl` to your launch script.

Using source directly rather than a built package, won't catch packaging mistakes
(e.g., a file missing from `[tool.setuptools.package-data]`). Before releasing, install into a test course
with `scripts/pl_course.sh install` at least once.

On Linux, files created by Docker in the course directory may be owned by `root`.
