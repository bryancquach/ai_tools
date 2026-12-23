total_area <- function(shapes) {
  sum(vapply(shapes, area, numeric(1)))
}

scaled <- function(x) {
  square <- NULL  # a local binding, not a use of square()
  helpers_square(x) * default_n
}

helpers_square <- function(x) square(x)

first_two <- function(x) utils::head(x, 2)

unit_circle <- function() new("Circle", r = 1)
