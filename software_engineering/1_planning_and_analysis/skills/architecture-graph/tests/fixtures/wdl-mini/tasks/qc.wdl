version 1.0

task report {
  input {
    File sam
  }
  command {
    Rscript /opt/tools/plot_qc.R ${sam}
  }
}
