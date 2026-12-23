# R extractor for collect_metrics.py (base R only; no packages required).
#
# Usage: Rscript --vanilla r_metrics.R --root DIR --filelist FILE
# Prints the shared extractor JSON schema (see collect_metrics.py) to stdout.
# Files are parsed, never sourced or evaluated.

args <- commandArgs(trailingOnly = TRUE)
arg_value <- function(flag) {
  i <- which(args == flag)
  if (length(i) == 0) stop("missing ", flag)
  args[i + 1]
}
root <- arg_value("--root")
files <- readLines(arg_value("--filelist"), warn = FALSE)
files <- files[nzchar(files)]

# ---------------------------------------------------------------- JSON writer
json_esc <- function(s) {
  s <- enc2utf8(as.character(s))
  s <- gsub("\\", "\\\\", s, fixed = TRUE)
  s <- gsub("\"", "\\\"", s, fixed = TRUE)
  s <- gsub("\n", "\\n", s, fixed = TRUE)
  s <- gsub("\r", "\\r", s, fixed = TRUE)
  s <- gsub("\t", "\\t", s, fixed = TRUE)
  s <- gsub("[[:cntrl:]]", " ", s)
  paste0("\"", s, "\"")
}
json_scalar <- function(v) {
  if (is.na(v)) return("null")
  if (is.logical(v)) return(if (v) "true" else "false")
  if (is.numeric(v)) return(format(v, scientific = FALSE, trim = TRUE, digits = 15))
  json_esc(v)
}
# Lists with names -> objects; unnamed lists -> arrays; I(x) atomic -> array;
# length-1 atomic -> scalar; class "json_object" empty list -> {}.
to_json <- function(x) {
  if (is.null(x)) return("null")
  if (is.list(x)) {
    if (length(x) == 0) return(if (inherits(x, "json_object")) "{}" else "[]")
    if (!is.null(names(x))) {
      parts <- vapply(seq_along(x), function(i) paste0(json_esc(names(x)[i]), ":", to_json(x[[i]])), "")
      return(paste0("{", paste(parts, collapse = ","), "}"))
    }
    return(paste0("[", paste(vapply(x, to_json, ""), collapse = ","), "]"))
  }
  if (length(x) == 1 && !inherits(x, "AsIs")) return(json_scalar(x))
  paste0("[", paste(vapply(as.vector(x), json_scalar, ""), collapse = ","), "]")
}
arr <- function(x) I(as.character(x))
obj <- function() structure(list(), class = "json_object")

# ---------------------------------------------------------------- helpers
callee_name <- function(e) {
  f <- e[[1]]
  if (is.name(f)) return(as.character(f))
  if (is.call(f) && is.name(f[[1]]) && as.character(f[[1]]) %in% c("::", ":::")) return(as.character(f[[3]]))
  ""
}
is_call_to <- function(e, nms) is.call(e) && callee_name(e) %in% nms
is_function_expr <- function(e) is.call(e) && is.name(e[[1]]) && identical(as.character(e[[1]]), "function")
is_missing_arg <- function(d) is.name(d) && identical(as.character(d), "")

CONTROL <- c("if", "for", "while", "repeat")
BRANCH <- c("if", "for", "while", "repeat", "&&", "||", "switch")
RAISE <- c("stop", "abort", "cli_abort", "stopifnot", "rlang_abort")
HANDLE <- c("tryCatch", "try", "withCallingHandlers", "suppressWarnings", "suppressMessages", "try_fetch")
# Calls whose arguments count as a *use* of a parameter rather than forwarding it.
NON_FORWARD <- c("missing", "force", "is.null", "match.arg", "stopifnot", "return", "invisible",
                 "function", "if", "for", "while", "repeat", "switch", "length", "nchar",
                 "is.na", "inherits", "class", "identical", "isTRUE", "isFALSE", "print", "cat",
                 "message", "warning", "stop", "paste", "paste0", "sprintf", "format")

walk <- function(e, f) {
  f(e)
  if (is.call(e) || is.pairlist(e)) for (k in as.list(e)) if (!missing(k) && !is.null(k)) walk(k, f)
}

safe_list <- function(e) {
  # as.list on a call, dropping empty (missing) arguments safely
  out <- list()
  el <- as.list(e)
  for (i in seq_along(el)) {
    v <- el[[i]]
    if (is.name(v) && identical(as.character(v), "")) next
    out[[length(out) + 1]] <- v
  }
  out
}

count_metrics <- function(body) {
  stmts <- 0L; cx <- 1L; raises <- character(); handlers <- 0L; broad <- 0L; nulls <- 0L
  visit <- function(e) {
    if (!is.call(e)) return(invisible())
    fn <- callee_name(e)
    if (fn == "{") stmts <<- stmts + (length(e) - 1L)
    if (fn %in% BRANCH) cx <<- cx + 1L
    if (fn %in% RAISE) raises <<- c(raises, fn)
    if (fn %in% HANDLE) {
      handlers <<- handlers + 1L
      nm <- names(e)
      if (fn == "try" || (!is.null(nm) && "error" %in% nm)) broad <<- broad + 1L
    }
    if (fn %in% c("is.null", "missing")) nulls <<- nulls + 1L
    for (k in safe_list(e)[-1]) if (is.call(k)) visit(k)
  }
  if (!is_call_to(body, "{")) stmts <- 1L
  if (is.call(body)) visit(body)
  list(statements = stmts, complexity = cx, raises = sort(unique(raises)),
       handlers = handlers, broad_handlers = broad, null_checks = nulls)
}

nesting <- function(e, d = 0L) {
  if (!is.call(e)) return(d)
  best <- d
  fn <- callee_name(e)
  parts <- safe_list(e)[-1]
  for (i in seq_along(parts)) {
    k <- parts[[i]]
    if (!is.call(k)) next
    nd <- d
    if (callee_name(k) %in% CONTROL) {
      # `else if` (an if in the else slot of an if) stays at the same depth
      is_elif <- fn == "if" && i == 3 && callee_name(k) == "if"
      if (!is_elif) nd <- d + 1L
    }
    best <- max(best, nesting(k, nd))
  }
  best
}

passthrough <- function(body, params) {
  b <- body
  while (is_call_to(b, "{") && length(b) == 2) b <- b[[2]]
  if (is_call_to(b, c("return", "invisible")) && length(b) == 2) b <- b[[2]]
  if (!is.call(b)) return(NULL)
  fn <- callee_name(b)
  if (fn == "" || fn %in% c(CONTROL, "{", "<-", "=", "<<-", "function") || grepl("^[^A-Za-z.]", fn)) return(NULL)
  cargs <- safe_list(b)[-1]
  fwd <- character(); extra <- 0L
  for (a in cargs) {
    if (is.name(a) && as.character(a) %in% params) fwd <- c(fwd, as.character(a)) else extra <- extra + 1L
  }
  ratio <- if (length(params)) length(unique(fwd)) / length(params) else 1
  if (ratio >= 0.8 && extra <= 1) {
    return(list(target = paste(deparse(b[[1]]), collapse = ""), forwarded_ratio = round(ratio, 2), extra_args = extra))
  }
  NULL
}

forwarded_only <- function(body, params) {
  if (!length(params)) return(list())
  total <- setNames(integer(length(params)), params)
  direct <- setNames(integer(length(params)), params)
  callees <- setNames(vector("list", length(params)), params)
  visit <- function(e, ctx) {
    if (is.name(e)) {
      nm <- as.character(e)
      if (nm %in% params) {
        total[nm] <<- total[nm] + 1L
        if (!is.null(ctx)) {
          direct[nm] <<- direct[nm] + 1L
          callees[[nm]] <<- unique(c(callees[[nm]], ctx))
        }
      }
      return(invisible())
    }
    if (!is.call(e)) return(invisible())
    fn <- callee_name(e)
    visit(e[[1]], NULL)
    real_call <- nzchar(fn) && !grepl("^[^A-Za-z.]", fn) && !(fn %in% NON_FORWARD)
    for (k in safe_list(e)[-1]) {
      if (is.name(k)) visit(k, if (real_call) fn else NULL) else visit(k, NULL)
    }
  }
  visit(body, NULL)
  out <- list()
  for (p in params) {
    if (total[p] > 0 && total[p] == direct[p]) out[[length(out) + 1]] <- list(param = p, callees = arr(callees[[p]]))
  }
  out
}

doc_lines_above <- function(lines, start) {
  n <- 0L; i <- start - 1L
  while (i >= 1 && grepl("^\\s*#'", lines[i])) { n <- n + 1L; i <- i - 1L }
  n
}

find_namespace <- function(rel) {
  d <- dirname(file.path(root, rel))
  root_n <- normalizePath(root, mustWork = FALSE)
  repeat {
    cand <- file.path(d, "NAMESPACE")
    if (file.exists(cand)) return(cand)
    if (normalizePath(d, mustWork = FALSE) == root_n || dirname(d) == d) return(NULL)
    d <- dirname(d)
  }
}
ns_cache <- new.env()
namespace_exports <- function(rel) {
  ns <- find_namespace(rel)
  if (is.null(ns)) return(NULL)
  if (!is.null(ns_cache[[ns]])) return(ns_cache[[ns]])
  txt <- paste(readLines(ns, warn = FALSE), collapse = "\n")
  grab <- function(directive) {
    m <- gregexpr(paste0(directive, "\\(([^)]*)\\)"), txt)
    hits <- regmatches(txt, m)[[1]]
    inner <- sub(paste0("^", directive, "\\("), "", sub("\\)$", "", hits))
    trimws(gsub("[\"`]", "", unlist(strsplit(inner, ","))))
  }
  s3 <- grab("S3method")
  s3_names <- character()
  if (length(s3)) {
    # S3method(generic, class) -> generic.class (pairs)
    for (i in seq(1, length(s3) - 1, by = 2)) s3_names <- c(s3_names, paste0(s3[i], ".", s3[i + 1]))
  }
  res <- list(exports = c(grab("export"), s3_names, grab("exportMethods"), grab("exportClasses")),
              patterns = grab("exportPattern"))
  ns_cache[[ns]] <- res
  res
}
is_public <- function(name, rel) {
  ex <- namespace_exports(rel)
  if (is.null(ex)) return(!startsWith(name, "."))
  if (name %in% ex$exports) return(TRUE)
  for (p in ex$patterns) if (grepl(p, name)) return(TRUE)
  FALSE
}

# ---------------------------------------------------------------- per file
result <- list(functions = list(), classes = list(), interface = list(), deps = obj(),
               calls = list(), errors = list(), approximate = FALSE, tool = "r-parse")

add_function <- function(rel, lines, qualname, name, fexpr, kind, public) {
  fml <- fexpr[[2]]
  params <- if (is.null(fml)) character() else names(fml)
  required <- if (is.null(fml)) 0L else sum(vapply(seq_along(fml), function(i) {
    names(fml)[i] != "..." && is_missing_arg(fml[[i]])
  }, logical(1)))
  body <- fexpr[[3]]
  sr <- if (length(fexpr) >= 4 && inherits(fexpr[[4]], "srcref")) fexpr[[4]] else NULL
  start <- if (!is.null(sr)) as.integer(sr[1]) else NA_integer_
  end <- if (!is.null(sr)) as.integer(sr[3]) else NA_integer_
  m <- count_metrics(body)
  pt <- passthrough(body, params)
  rec <- list(
    file = rel, module = rel, name = name, qualname = qualname, kind = kind,
    line = start, end_line = end, params = arr(params), n_params = length(params),
    n_required = required, statements = m$statements, complexity = m$complexity,
    max_nesting = nesting(body), public = public,
    doc_lines = if (is.na(start)) 0L else doc_lines_above(lines, start),
    raises = arr(m$raises), handlers = m$handlers, broad_handlers = m$broad_handlers,
    null_checks = m$null_checks, passthrough = pt,
    forwarded_only = if (is.null(pt)) forwarded_only(body, params) else list()
  )
  result$functions[[length(result$functions) + 1]] <<- rec
  if (public) result$interface[[length(result$interface) + 1]] <<-
    list(module = rel, file = rel, name = qualname, n_params = length(params))
  rec
}

assign_parts <- function(e) {
  if (is_call_to(e, c("<-", "=", "<<-")) && length(e) == 3) {
    lhs <- e[[2]]
    nm <- if (is.name(lhs)) as.character(lhs) else if (is.character(lhs)) lhs else NULL
    if (!is.null(nm)) return(list(name = nm, value = e[[3]]))
  }
  NULL
}

handle_r6 <- function(rel, lines, cls, call, line, kind) {
  cls_public <- is_public(cls, rel)
  n_methods <- 0L; n_public <- 0L
  sections <- if (kind == "R6") c("public", "private", "active") else c("methods")
  el <- as.list(call)
  init_params <- 0L
  for (sec in sections) {
    lst <- el[[sec]]
    if (is.null(lst) || !is_call_to(lst, "list")) next
    items <- as.list(lst)[-1]
    for (nm in names(items)) {
      v <- items[[nm]]
      if (!is_function_expr(v)) next
      n_methods <- n_methods + 1L
      pub <- sec != "private"
      if (pub) n_public <- n_public + 1L
      rec <- add_function(rel, lines, paste0(cls, "$", nm), nm, v, "method",
                          cls_public && pub && nm != "initialize")
      if (nm == "initialize") init_params <- rec$n_params
    }
  }
  result$classes[[length(result$classes) + 1]] <<- list(
    file = rel, module = rel, name = cls, line = line, end_line = line,
    n_methods = n_methods, n_public_methods = n_public, bases = arr(character()), public_fields = NULL)
  if (cls_public) result$interface[[length(result$interface) + 1]] <<-
    list(module = rel, file = rel, name = cls, n_params = init_params)
}

analyse <- function(rel) {
  path <- file.path(root, rel)
  exprs <- tryCatch(parse(path, keep.source = TRUE, encoding = "UTF-8"), error = function(e) e)
  if (inherits(exprs, "error")) {
    result$errors[[length(result$errors) + 1]] <<- list(file = rel, error = substr(conditionMessage(exprs), 1, 200))
    return(invisible())
  }
  lines <- readLines(path, warn = FALSE, encoding = "UTF-8")
  srcrefs <- attr(exprs, "srcref")
  s4_classes <- character(); s4_methods <- character()
  for (i in seq_along(exprs)) {
    e <- exprs[[i]]
    line <- if (!is.null(srcrefs)) as.integer(srcrefs[[i]][1]) else NA_integer_
    a <- assign_parts(e)
    if (!is.null(a) && is_function_expr(a$value)) {
      add_function(rel, lines, a$name, a$name, a$value, "function", is_public(a$name, rel))
    } else if (!is.null(a) && is_call_to(a$value, "R6Class")) {
      cls <- { v <- a$value[[2]]; if (is.character(v)) v else a$name }
      handle_r6(rel, lines, cls, a$value, line, "R6")
    } else if (!is.null(a) && is_call_to(a$value, "setRefClass")) {
      cls <- { v <- a$value[[2]]; if (is.character(v)) v else a$name }
      handle_r6(rel, lines, cls, a$value, line, "RC")
    } else if (is_call_to(e, c("setMethod", "setReplaceMethod"))) {
      el <- as.list(e)
      generic <- if (is.character(el[[2]])) el[[2]] else paste(deparse(el[[2]]), collapse = "")
      sig <- if (length(el) >= 3) paste(deparse(el[[3]]), collapse = "") else ""
      def <- if (!is.null(el$definition)) el$definition else if (length(el) >= 4) el[[4]] else NULL
      if (is_function_expr(def)) {
        s4_methods <- c(s4_methods, gsub("^c\\(|\\)$|\"", "", sig))
        add_function(rel, lines, paste0(generic, ",", gsub("\"", "", sig)), generic, def, "s4method",
                     is_public(generic, rel))
      }
    } else if (is_call_to(e, "setClass")) {
      v <- e[[2]]
      if (is.character(v)) s4_classes <- c(s4_classes, v)
      result$classes[[length(result$classes) + 1]] <<- list(
        file = rel, module = rel, name = if (is.character(v)) v else "?", line = line, end_line = line,
        n_methods = NA_integer_, n_public_methods = NA_integer_, bases = arr(character()), public_fields = NULL)
    }
  }
  # attribute S4 methods defined in this file to S4 classes defined in this file
  for (j in seq_along(result$classes)) {
    c_ <- result$classes[[j]]
    if (identical(c_$file, rel) && is.na(c_$n_methods)) {
      k <- sum(vapply(strsplit(s4_methods, ","), function(s) trimws(s[1]) == c_$name, logical(1)))
      result$classes[[j]]$n_methods <<- k
      result$classes[[j]]$n_public_methods <<- k
    }
  }
  pd <- getParseData(exprs)
  calls <- if (is.null(pd)) character() else unique(pd$text[pd$token == "SYMBOL_FUNCTION_CALL"])
  src <- regmatches(lines, regexpr("source\\(\\s*[\"'][^\"']+[\"']", lines))
  src <- sub("^source\\(\\s*[\"']", "", sub("[\"']$", "", src))
  result$deps[[rel]] <<- arr(c(paste0("call:", calls), paste0("source:", src)))
}

for (rel in files) analyse(rel)
cat(to_json(result))
