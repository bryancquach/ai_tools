version 1.0

# Alignment tasks
task bwa {
  input {
    File reads
  }
  command <<<
    bwa mem ref.fa ~{reads} > out.sam
  >>>
  output {
    File sam = "out.sam"
  }
}

task unusedTask {
  command {
    echo "never called"
  }
}
