#' Area of a shape
setGeneric("area", function(shape) standardGeneric("area"))

setClass("Shape", representation("VIRTUAL"))

setClass("Circle", contains = "Shape", representation(r = "numeric"))

setMethod("area", "Circle", function(shape) pi * shape@r^2)
