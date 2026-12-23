#!/usr/bin/env Rscript
source("lib/util.R")
library(minir)

args <- commandArgs(trailingOnly = TRUE)
print(helper_fn(1))
print(minir::total_area(list()))
print(stringr::str_length("abc"))
