package com.acme.app

import com.acme.core.*
import com.acme.core.Repo as Store
import com.acme.database.tables.Users

class Service(private val store: Store) : Store by store {
    fun run(): String = helper(Model(1)).toString().slug() + Users.NAME

    val workflow = "workflows/main.wdl"
    val text = "uses $LIMIT and not Model in a string"
}
