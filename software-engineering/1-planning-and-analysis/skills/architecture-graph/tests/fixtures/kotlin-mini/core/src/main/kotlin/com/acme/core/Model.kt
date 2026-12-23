package com.acme.core

/* A model. /* nested */ still a comment */
data class Model(val id: Int) {
    fun describe(): String = "model ${id}"
}

interface Repo {
    fun find(): Model
}

fun String.slug(): String = lowercase().replace(" ", "-")
