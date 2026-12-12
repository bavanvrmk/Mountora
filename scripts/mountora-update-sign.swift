#!/usr/bin/env swift
import CryptoKit
import Darwin
import Foundation

enum Usage: Error { case invalidArguments }
umask(0o077)
let arguments = Array(CommandLine.arguments.dropFirst())
func file(_ index: Int) -> URL { URL(fileURLWithPath: arguments[index]) }
switch (arguments.first, arguments.count) {
case ("generate", 3):
    let key = Curve25519.Signing.PrivateKey()
    try key.rawRepresentation.write(to: file(1), options: .withoutOverwriting)
    try key.publicKey.rawRepresentation.write(to: file(2), options: .withoutOverwriting)
case ("sign", 4):
    let key = try Curve25519.Signing.PrivateKey(rawRepresentation: Data(contentsOf: file(1)))
    let manifest = try Data(contentsOf: file(2))
    try key.signature(for: manifest).write(to: file(3), options: .withoutOverwriting)
case ("verify", 4):
    let key = try Curve25519.Signing.PublicKey(rawRepresentation: Data(contentsOf: file(1)))
    guard try key.isValidSignature(Data(contentsOf: file(3)), for: Data(contentsOf: file(2)))
    else { throw Usage.invalidArguments }
    print("Valid signature")
default:
    fputs("Usage: swift mountora-update-sign.swift generate PRIVATE PUBLIC | sign PRIVATE JSON SIGNATURE | verify PUBLIC JSON SIGNATURE\n", stderr)
    exit(2)
}
