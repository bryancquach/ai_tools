Counter <- R6::R6Class("Counter",
  inherit = BaseCounter,
  public = list(
    add = function() {
      self$n <- self$n + 1
      invisible(self)
    }
  )
)
