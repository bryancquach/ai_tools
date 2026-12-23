package com.acme.core

import com.acme.app.Service

fun leak(s: Service) = s.run()
