# Token dump for the architecture-graph R extractor. Base R only; parse() never evaluates code.
#
# Usage: Rscript --vanilla r_extract.R <file-list> <out-file>
# Output (tab-separated, one record per line):
#   F <path>                       start of a file
#   T <line> <col> <token> <text>  terminal token (comments dropped; tabs/newlines in text blanked)
#   E <path> <message>             parse error for that file
args <- commandArgs(trailingOnly = TRUE)
files <- readLines(args[1], warn = FALSE, encoding = "UTF-8")
out <- file(args[2], open = "w", encoding = "UTF-8")
clean <- function(x) gsub("[\t\r\n]", " ", x)
for (f in files) {
  writeLines(paste("F", f, sep = "\t"), out)
  pd <- tryCatch({
    exprs <- parse(file = f, keep.source = TRUE, encoding = "UTF-8")
    getParseData(exprs, includeText = TRUE)
  }, error = function(e) e)
  if (inherits(pd, "error")) {
    writeLines(paste("E", f, clean(conditionMessage(pd)), sep = "\t"), out)
    next
  }
  if (is.null(pd) || nrow(pd) == 0) next
  pd <- pd[pd$terminal & pd$token != "COMMENT", c("line1", "col1", "token", "text")]
  pd <- pd[order(pd$line1, pd$col1), ]
  if (nrow(pd) > 0) {
    writeLines(paste("T", pd$line1, pd$col1, pd$token, clean(pd$text), sep = "\t"), out)
  }
}
close(out)
