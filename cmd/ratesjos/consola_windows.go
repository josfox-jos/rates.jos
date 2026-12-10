//go:build windows

package main

import "syscall"

// La consola de Windows no es UTF-8 por omisión: sin esto «·» y «—» salen como basura.
func init() {
	_, _, _ = syscall.NewLazyDLL("kernel32.dll").NewProc("SetConsoleOutputCP").Call(65001)
}
